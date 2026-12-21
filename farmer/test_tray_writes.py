from uuid import uuid4
from unittest.mock import patch

from django.core import signing
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.db import close_old_connections, connection, IntegrityError, transaction
from django.db.migrations.executor import MigrationExecutor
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
        self.plant.refresh_from_db()
        self.assertEqual(self.plant.last_tray_number, 0)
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

    def other_plant(self):
        return Plant.objects.create(name="Radish", seeds=20, pressure=1, blackout=1,
                                    harvest=7, medium_weight=400, packweight=50)

    def test_product_change_allocates_distinct_numbers_for_entire_batch(self):
        selected = [self.tray(1), self.tray(2)]
        target = self.other_plant()
        existing = self.tray(3)
        existing.name = target
        existing.save()
        edit_batch(self.edit_data(selected, name=target.pk))
        self.assertEqual(list(Tray.objects.filter(name=target).order_by("number").values_list(
            "number", flat=True)), [1, 2, 3])
        self.assertEqual(Tray.objects.values("fname").distinct().count(), 3)

    def test_single_tray_product_change_uses_model_allocator(self):
        from .dfunctions.edititems import updateitem
        selected = self.tray(1)
        target = self.other_plant()
        Tray.objects.create(name=target, number=1, medium=self.medium,
                            start=self.started, medium_weight=400, seeds_weight=20)
        self.assertTrue(updateitem(self.data(type="edit", id=selected.pk, name=target.pk), Tray, Dnewtray))
        selected.refresh_from_db()
        self.assertEqual((selected.number, selected.fname), (2, "Radish 2"))

    def test_deleted_highest_number_is_never_reused(self):
        self.tray(100).delete()
        create_trays(self.data(), self.user)
        self.assertEqual(list(Tray.objects.order_by("number").values_list("number", flat=True)), [101, 102])

    def test_stale_product_save_cannot_rewind_counter_after_deletion(self):
        self.tray(100).delete()
        self.plant.seeds = 25
        self.plant.save()
        self.assertEqual(self.tray(1).number, 101)

    def test_new_tray_cannot_request_legacy_exception(self):
        first = self.tray(1)
        second = Tray.objects.create(name=self.plant, number=first.number,
                                    legacy_number=True, medium=self.medium,
                                    start=self.started, medium_weight=400, seeds_weight=20)
        self.assertEqual(second.number, 2)
        self.assertFalse(second.legacy_number)

    def test_direct_saves_allocate_above_existing_or_deleted_numbers(self):
        first = self.tray(20)
        second = self.tray(20)
        self.assertEqual(second.number, 21)
        first.delete()
        second.delete()
        self.assertEqual(self.tray(20).number, 22)

    def test_database_rejects_duplicate_numbers_even_if_save_is_bypassed(self):
        first, second = self.tray(1), self.tray(2)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Tray.objects.filter(pk=second.pk).update(number=first.number)

    def test_partial_product_save_persists_new_number_and_label(self):
        selected = self.tray(7)
        selected.name = self.other_plant()
        selected.save(update_fields=["name"])
        selected.refresh_from_db()
        self.assertEqual((selected.number, selected.fname), (1, "Radish 1"))

    def test_partial_save_ignores_unsaved_identity_changes(self):
        selected = self.tray(7)
        selected.name = self.other_plant()
        selected.number = 500
        selected.location = "Shelf A"
        selected.save(update_fields=["location"])
        selected.refresh_from_db()
        self.assertEqual((selected.name_id, selected.number, selected.fname), (self.plant.pk, 7, "Pea 7"))


class TrayNumberMigrationTests(TransactionTestCase):
    def test_legacy_duplicates_keep_ids_numbers_and_harvest_links(self):
        before = [("farmer", "0028_bulk_tray_waste")]
        after = [("farmer", "0031_research_and_journals")]
        executor = MigrationExecutor(connection)
        executor.migrate(before)
        try:
            apps = executor.loader.project_state(before).apps
            plant = apps.get_model("farmer", "Plant").objects.create(
                name="Legacy pea", seeds=20, pressure=1, blackout=1,
                harvest=7, medium_weight=400, packweight=50)
            medium = apps.get_model("farmer", "Medium").objects.create(name="Soil", soil=100, coco=0)
            OldTray = apps.get_model("farmer", "Tray")
            fields = dict(name_id=plant.pk, medium_id=medium.pk, number=50,
                          fname="Legacy pea 50", start=timezone.now(), medium_weight=400, seeds_weight=20)
            first = OldTray.objects.create(**fields)
            second = OldTray.objects.create(**fields)
            harvest = apps.get_model("farmer", "Harvest").objects.create(
                tray_id=second.pk, date=timezone.now().date(), output=100)
            OldBulk = apps.get_model("farmer", "BulkHarvest")
            batch_fields = dict(Product_id=plant.pk, MediumMix_id=medium.pk, Trays=0,
                                Harvestdate=timezone.now().date(), PacksQtt=0, PacksWeight=0,
                                MixWeight=0, MediumWeightpacks=0, MediumWeightMix=0,
                                SeedsWeightPacks=0, SeedsWeightMix=0)
            known = OldBulk.objects.create(**batch_fields)
            unknown = OldBulk.objects.create(**batch_fields)
            OldTray.objects.filter(pk=first.pk).update(wasted_in_id=known.pk)
            executor = MigrationExecutor(connection)
            executor.migrate(after)
            self.assertEqual(list(Tray.objects.order_by("pk").values_list("pk", "number", "fname", "legacy_number")),
                             [(first.pk, 50, "Legacy pea 50", False), (second.pk, 50, "Legacy pea 50", True)])
            self.assertEqual(Harvest.objects.get(pk=harvest.pk).tray_id, second.pk)
            NewBulk = executor.loader.project_state(after).apps.get_model("farmer", "BulkHarvest")
            self.assertTrue(NewBulk.objects.get(pk=known.pk).waste_recorded)
            self.assertFalse(NewBulk.objects.get(pk=unknown.pk).waste_recorded)
            self.assertEqual(Tray.objects.get(pk=first.pk).wasted_in_id, known.pk)
            self.assertEqual(Tray.objects.get(pk=first.pk).waste_reason, "unknown")
            legacy = Tray.objects.get(pk=second.pk)
            legacy.location = "Shelf B"
            legacy.save()
            legacy.refresh_from_db()
            self.assertTrue(legacy.legacy_number)
            self.assertEqual(legacy.number, 50)
            Tray.objects.all().delete()
            new = Tray.objects.create(**fields)
            self.assertEqual(new.number, 51)
            self.assertFalse(new.legacy_number)
        finally:
            MigrationExecutor(connection).migrate(after)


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
