from uuid import uuid4
from unittest.mock import patch

from django.core import signing
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.db import close_old_connections
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from django.urls import reverse
from django.utils import timezone

from .dfunctions.trays import (
    SELECTION_SALT, TrayValidationError, create_trays, edit_batch, load_batch_form,
)
from .forms import Dnewtray
from .models import Harvest, Medium, Plant, Tray, TrayCreationRequest, User


class TrayWriteTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="tray-editor")
        self.client.force_login(self.user)
        self.plant = Plant.objects.create(name="Pea", seeds=20, pressure=1, blackout=1,
                                         harvest=7, medium_weight=400, packweight=50)
        self.medium = Medium.objects.create(name="Soil", soil=100, coco=0)
        self.started = timezone.now().replace(hour=0, minute=0, second=0, microsecond=0)

    def tray(self, number):
        return Tray.objects.create(name=self.plant, medium=self.medium, number=number,
                                   start=self.started, medium_weight=400, seeds_weight=20)

    def data(self, **overrides):
        result = {
            "type": "new", "name": self.plant.pk, "medium": self.medium.pk,
            "count": 2, "submission_id": str(uuid4()), "seeds_weight": 20,
            "medium_weight": 400, "start_year": self.started.year,
            "start_month": self.started.month, "start_day": self.started.day,
        }
        result.update(overrides)
        return result

    def edit_data(self, trays, **overrides):
        result = self.data(type="edit", id=trays[0].pk,
                           batch_selection=signing.dumps([t.pk for t in trays], salt=SELECTION_SALT),
                           count=len(trays), number=999)
        result.update(overrides)
        return result

    def test_batch_edit_preserves_numbers_and_does_not_widen_selection(self):
        unrelated = self.tray(22)
        selected = [self.tray(23), self.tray(24)]
        response = self.client.post(reverse("index"), self.edit_data(selected, seeds_weight=30))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(list(Tray.objects.order_by("pk").values_list("number", flat=True)), [22, 23, 24])
        unrelated.refresh_from_db()
        self.assertEqual(unrelated.seeds_weight, 20)
        self.assertEqual(list(Tray.objects.filter(pk__in=[t.pk for t in selected]).values_list("seeds_weight", flat=True)), [30, 30])

    def test_partial_batch_edit_uses_order_of_selected_ids(self):
        first, second = self.tray(1), self.tray(2)
        edit_batch(self.edit_data([second, first], count=1, seeds_weight=30))
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual((first.seeds_weight, second.seeds_weight), (20, 30))

    def test_batch_delete_only_deletes_selected_trays(self):
        unrelated = self.tray(1)
        selected = [self.tray(2), self.tray(3)]
        edit_batch(self.edit_data(selected, type="delete", count=1))
        self.assertSetEqual(set(Tray.objects.values_list("pk", flat=True)), {unrelated.pk, selected[1].pk})

    def test_invalid_batch_edit_does_not_partially_save(self):
        selected = [self.tray(1), self.tray(2)]
        with self.assertRaises(TrayValidationError):
            edit_batch(self.edit_data(selected, seeds_weight="invalid"))
        self.assertEqual(list(Tray.objects.values_list("seeds_weight", flat=True)), [20, 20])

    def test_stale_or_tampered_selection_is_rejected(self):
        selected = [self.tray(1), self.tray(2)]
        for overrides in ({"count": 3}, {"count": 0}, {"batch_selection": "tampered"}):
            with self.subTest(overrides=overrides), self.assertRaises(TrayValidationError):
                edit_batch(self.edit_data(selected, **overrides))
        Harvest.objects.create(tray=selected[1], date=self.started.date(), output=100)
        with self.assertRaises(TrayValidationError):
            edit_batch(self.edit_data(selected))
        self.assertEqual(Tray.objects.count(), 2)

    def test_load_batch_preserves_original_selection_in_hidden_field(self):
        selected = [self.tray(1), self.tray(2)]
        form = load_batch_form(str([t.pk for t in selected]))
        self.assertEqual(signing.loads(form.initial["batch_selection"], salt=SELECTION_SALT), [t.pk for t in selected])
        self.assertNotIn("number", form.fields)

    def test_replaying_creation_does_not_create_more_trays(self):
        data = self.data()
        for endpoint in ("index", "traylist", "index"):
            response = self.client.post(reverse(endpoint), data)
            self.assertEqual(response.status_code, 302)
        self.assertEqual(Tray.objects.count(), 2)
        self.assertEqual(TrayCreationRequest.objects.count(), 1)

    def test_separate_submissions_can_create_identical_physical_batches(self):
        self.tray(100)
        create_trays(self.data(), self.user)
        create_trays(self.data(), self.user)
        self.assertEqual(list(Tray.objects.order_by("number").values_list("number", flat=True)), [100, 101, 102, 103, 104])

    def test_used_submission_cannot_change_payload_or_owner(self):
        data = self.data()
        create_trays(data, self.user)
        with self.assertRaises(TrayValidationError):
            create_trays({**data, "count": 3}, self.user)
        other_user = User.objects.create_user(username="other-editor")
        with self.assertRaises(TrayValidationError):
            create_trays(data, other_user)
        self.assertEqual(Tray.objects.count(), 2)

    def test_creation_failure_rolls_back_entire_batch_and_allows_retry(self):
        data = self.data()
        real_create = Tray.objects.create
        calls = 0

        def fail_second(**kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("Simulated write failure")
            return real_create(**kwargs)

        with patch.object(Tray.objects, "create", side_effect=fail_second):
            with self.assertRaises(RuntimeError):
                create_trays(data, self.user)
        self.assertEqual(Tray.objects.count(), 0)
        self.assertEqual(TrayCreationRequest.objects.count(), 0)
        create_trays(data, self.user)
        self.assertEqual(Tray.objects.count(), 2)

    def test_invalid_creation_does_not_claim_submission(self):
        for overrides in ({"count": 0}, {"count": -1}, {"submission_id": ""}, {"seeds_weight": "bad"}):
            with self.subTest(overrides=overrides), self.assertRaises(TrayValidationError):
                create_trays(self.data(**overrides), self.user)
        self.assertEqual(TrayCreationRequest.objects.count(), 0)
        self.assertEqual(Tray.objects.count(), 0)

    def test_each_new_form_has_a_fresh_submission_id(self):
        self.assertNotEqual(Dnewtray().initial["submission_id"], Dnewtray().initial["submission_id"])


class ConcurrentTrayCreationTests(TransactionTestCase):
    @skipUnlessDBFeature("has_select_for_update")
    def test_concurrent_batches_get_distinct_numbers(self):
        self.run_concurrent_creation(same_submission=False, expected=4)

    @skipUnlessDBFeature("has_select_for_update")
    def test_concurrent_retries_create_one_batch(self):
        self.run_concurrent_creation(same_submission=True, expected=2)

    def run_concurrent_creation(self, same_submission, expected):
        user = User.objects.create_user(username="concurrent-trays")
        plant = Plant.objects.create(name="Pea", seeds=20, pressure=1, blackout=1,
                                     harvest=7, medium_weight=400, packweight=50)
        medium = Medium.objects.create(name="Soil", soil=100, coco=0)
        submission = uuid4()
        barrier = Barrier(2)

        def submit():
            close_old_connections()
            try:
                data = {
                    "name": plant.pk, "medium": medium.pk, "count": 2,
                    "submission_id": submission if same_submission else uuid4(),
                    "seeds_weight": 20, "medium_weight": 400,
                    "start_year": 2026, "start_month": 12, "start_day": 2,
                }
                barrier.wait(timeout=10)
                create_trays(data, user)
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(submit) for _ in range(2)]
            for future in futures:
                future.result(timeout=20)
        self.assertEqual(Tray.objects.count(), expected)
        self.assertEqual(Tray.objects.values("number").distinct().count(), expected)
