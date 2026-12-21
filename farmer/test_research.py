"""Phase 3 contracts: isolated R&D writes, journal history and private image access.

Tests use disposable DB tables/private directories, never the production database
or media root. Assertions follow user workflows and preserve commercial metrics.
"""
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase, Client, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from PIL import Image

from .analytics import BEIRUT, production_dashboard
from .models import Experiment, TestingTray, JournalEntry, JournalImage, Plant, Medium, User, Tray, Harvest, BulkHarvest
from .research_forms import JournalForm
from .research_services import (ResearchValidationError, create_testing_trays, save_experiment,
                                save_journal, complete_tray, complete_experiment, research_materials,
                                comparison_context, observation_context, dashboard_context)
from .research_services import save_experiment_results


class ResearchTests(TestCase):
    """Shared actual-input fixtures; optional fields deliberately start unknown."""
    def setUp(self):
        """Create catalogs/user and isolate every photo path inside a temporary root."""
        self.temp = TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / ".test-artifacts")
        self.addCleanup(self.temp.cleanup)
        self.storage_settings = override_settings(RESEARCH_IMAGE_ROOT=Path(self.temp.name))
        self.storage_settings.enable()
        self.addCleanup(self.storage_settings.disable)
        self.user = User.objects.create_user(username="researcher")
        self.client.force_login(self.user)
        self.crop = Plant.objects.create(name="Radish", seeds=23, medium_weight=3000, packweight=50, harvest=9, pressure=1, blackout=1)
        self.medium = Medium.objects.create(name="Coco", soil=0, coco=100)
        self.start = date(2026, 12, 1)

    def tray_data(self, **values):
        """Return a minimal valid testing-tray POST; keyword overrides vary methods."""
        return {"crop": self.crop.pk, "seeded_on": self.start.isoformat(), "tray_count": 1, **values}

    def entry_data(self, **values):
        """Return a quick note with a Beirut-local timestamp and optional measurements."""
        return {"observed_at": "2026-12-02T09:30", "kind": "observation", "notes": "Leaves opening", **values}

    def experiment(self):
        """Create a parent through the real service, not a commercial production path."""
        return save_experiment({"name": "Covering trial", "crop": self.crop.pk, "start_date": self.start,
                                "status": "active", "objective": "Germination"})

    def photo(self, name="photo.png", size=(1000, 600)):
        """Return generated PNG bytes as an upload; no external photo source is used."""
        buffer = BytesIO()
        Image.new("RGB", size, color=(40, 130, 60)).save(buffer, format="PNG")
        return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/png")

    def test_standalone_minimal_and_multi_tray_experiment(self):
        """Check stable distinct IDs and optional inputs for standalone/grouped trays."""
        standalone = create_testing_trays(self.tray_data(), self.user)[0]
        self.assertIsNone(standalone.experiment_id)
        self.assertIsNone(standalone.seed_grams)
        self.assertEqual(standalone.entries.get().growing_day, 0)
        self.assertTrue(standalone.entries.get().date_only)
        parent = self.experiment()
        trays = create_testing_trays(self.tray_data(experiment=parent.pk, tray_count=3, seed_grams="12.5"), self.user)
        self.assertEqual(len({tray.identifier for tray in trays}), 3)
        self.assertEqual(parent.trays.count(), 3)
        self.assertEqual(trays[0].seed_grams, Decimal("12.5"))
        self.assertFalse(Tray.objects.exists())

    def test_methods_can_differ_without_crop_defaults_rewriting_inputs(self):
        """Change catalog defaults after seeding; initial snapshots must remain exact."""
        parent = self.experiment()
        first = create_testing_trays(self.tray_data(experiment=parent.pk, seed_grams="10", medium_ml="2000", covering_method="Paper"), self.user)[0]
        second = create_testing_trays(self.tray_data(experiment=parent.pk, seed_grams="20", medium_ml="3000", covering_method="Lid", is_control="on"), self.user)[0]
        self.crop.seeds, self.crop.medium_weight = 100, 9000
        self.crop.save()
        first.refresh_from_db()
        self.assertEqual((first.seed_grams, first.medium_ml, first.covering_method), (10, 2000, "Paper"))
        self.assertEqual(second.covering_method, "Lid")
        self.assertTrue(second.is_control)

    def test_parent_crop_count_and_date_validation_is_atomic(self):
        """Reject inconsistent parents, fractional counts and negative actual inputs."""
        parent = self.experiment()
        other = Plant.objects.create(name="Pea", seeds=10, medium_weight=1000, packweight=50, harvest=7, pressure=1, blackout=1)
        for values in [{"tray_count": "1.5"}, {"seed_grams": "-1"}, {"experiment": parent.pk, "crop": other.pk},
                       {"experiment": parent.pk, "seeded_on": "2026-11-30"}]:
            with self.subTest(values=values), self.assertRaises(ResearchValidationError):
                create_testing_trays(self.tray_data(**values), self.user)
        self.assertFalse(TestingTray.objects.exists())

    def test_quick_journal_edit_and_beirut_day_zero(self):
        """Allow multiple notes/day and edits, deriving growing day from local dates."""
        tray = create_testing_trays(self.tray_data(), self.user)[0]
        entry = save_journal(self.entry_data(), {}, tray, self.user)
        second = save_journal(self.entry_data(notes="Second note"), {}, tray, self.user)
        self.assertNotEqual(entry.pk, second.pk)
        self.assertEqual(entry.growing_day, 1)
        self.assertFalse(entry.date_only)
        edited = save_journal(self.entry_data(notes="Corrected note"), {}, tray, self.user, entry)
        self.assertEqual(edited.notes, "Corrected note")
        self.assertEqual(edited.created_by_id, self.user.pk)
        entry.observed_at = datetime.fromisoformat("2026-11-30T22:30:00+00:00")
        self.assertEqual(entry.growing_day, 0)

    def test_invalid_and_empty_measurements_are_not_invented(self):
        """Validate ranges/units and reject contentless observations; explicit No is data."""
        tray = create_testing_trays(self.tray_data(), self.user)[0]
        for values in [{"humidity_percent": 101}, {"water_ph": 15}, {"light_hours": 25},
                       {"observed_at": "2026-11-30T12:00"}, {"light_intensity": 100}, {"notes": ""}]:
            with self.subTest(values=values), self.assertRaises(ResearchValidationError):
                save_journal(self.entry_data(**values), {}, tray, self.user)
        form = JournalForm(self.entry_data(notes="", visible_mold="false"), tray=tray)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIs(form.cleaned_data["visible_mold"], False)

    def test_conditions_retain_timeline_history_and_unknown_chart_gaps(self):
        """Store later conditions as new entries; charts preserve missing growing days."""
        parent = self.experiment()
        tray = create_testing_trays(self.tray_data(experiment=parent.pk, covering_method="Paper"), self.user)[0]
        first = save_journal(self.entry_data(temperature_c="20", covering_method="Lid"), {}, tray, self.user)
        save_journal(self.entry_data(observed_at="2026-12-04T09:30", temperature_c="24"), {}, tray, self.user)
        result = comparison_context(parent.trays.select_related("medium").prefetch_related("entries"))
        self.assertEqual(result["charts"][0]["labels"], ["Day 1", "Day 2", "Day 3"])
        self.assertEqual(result["charts"][0]["series"][0]["values"], [20, None, 24])
        tray.refresh_from_db(); first.refresh_from_db()
        self.assertEqual((tray.covering_method, first.covering_method), ("Paper", "Lid"))

    def test_images_are_optimized_private_and_keep_original_context(self):
        """Save two images, validate JPEG resizing and require login for both sizes."""
        tray = create_testing_trays(self.tray_data(), self.user)[0]
        entry = save_journal(self.entry_data(image_description="Mold inspection"), {"images": [self.photo(size=(2500, 1600)), self.photo()]}, tray, self.user)
        self.assertEqual(entry.images.count(), 2)
        photo = entry.images.first()
        with Image.open(photo.image.path) as full:
            self.assertEqual(full.format, "JPEG")
            self.assertLessEqual(max(full.size), 2048)
        with Image.open(photo.thumbnail.path) as thumb:
            self.assertLessEqual(max(thumb.size), 360)
        with self.assertRaises(ValueError):
            _ = photo.image.url
        response = self.client.get(reverse("research-image", args=[photo.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/jpeg")
        self.assertEqual(response["Cache-Control"], "private, no-store")
        response.close()
        self.client.logout()
        self.assertEqual(self.client.get(reverse("research-thumbnail", args=[photo.pk])).status_code, 302)
        exported = observation_context(entry)
        self.assertEqual((exported["tray_id"], exported["growing_day"]), (tray.pk, 1))
        self.assertNotIn(self.temp.name, str(exported))

    def test_invalid_upload_size_count_and_storage_rollback(self):
        """Reject fake/large/excessive files and clean stored bytes if SQL persistence fails."""
        tray = create_testing_trays(self.tray_data(), self.user)[0]
        fake = SimpleUploadedFile("photo.jpg", b"not an image", content_type="image/jpeg")
        large = SimpleUploadedFile("photo.png", b"x" * (8 * 1024 * 1024 + 1))
        for uploads in [[fake], [large], [self.photo() for _ in range(11)]]:
            with self.assertRaises(ResearchValidationError):
                save_journal(self.entry_data(), {"images": uploads}, tray, self.user)
        self.assertEqual(tray.entries.count(), 1)
        with patch.object(JournalImage.objects, "create", side_effect=RuntimeError("write failure")):
            with self.assertRaises(RuntimeError):
                save_journal(self.entry_data(), {"images": [self.photo()]}, tray, self.user)
        self.assertFalse(JournalImage.objects.exists())
        self.assertFalse(list(Path(self.temp.name).rglob("*.jpg")))

    def test_photo_removal_and_journal_cascade_cleanup(self):
        """POST removal deletes only its image; journal deletion cleans remaining files after commit."""
        tray = create_testing_trays(self.tray_data(), self.user)[0]
        entry = save_journal(self.entry_data(), {"images": [self.photo(), self.photo()]}, tray, self.user)
        first, second = list(entry.images.all())
        path = first.image.path
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("research-image-delete", args=[first.pk]))
        self.assertFalse(Path(path).exists())
        self.assertTrue(JournalImage.objects.filter(pk=second.pk).exists())
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("research-entry-delete", args=[entry.pk]))
        self.assertFalse(JournalImage.objects.exists())
        self.assertFalse(list(Path(self.temp.name).rglob("*.jpg")))

    def test_image_descriptions_and_get_removal_have_no_side_effects(self):
        """Descriptions are per-photo, escaped, and GET confirmation never deletes data."""
        tray = create_testing_trays(self.tray_data(), self.user)[0]
        entry = save_journal(self.entry_data(), {"images": [self.photo()]}, tray, self.user)
        photo = entry.images.get()
        self.client.get(reverse("research-image-delete", args=[photo.pk]))
        self.assertTrue(JournalImage.objects.filter(pk=photo.pk).exists())
        self.client.post(reverse("research-image-edit", args=[photo.pk]), {"description": "<script>unsafe</script>"})
        self.assertContains(self.client.get(tray.get_absolute_url()), "&lt;script&gt;unsafe&lt;/script&gt;")

    def test_completion_and_experiment_result_require_terminal_trays(self):
        """A parent cannot finish early; harvest/waste outcomes are recorded exactly once."""
        parent = self.experiment()
        first, second = create_testing_trays(self.tray_data(experiment=parent.pk, tray_count=2), self.user)
        result = {"completed_on": "2026-12-10", "outcome": "successful", "conclusion": "Lid improved growth"}
        with self.assertRaises(ResearchValidationError):
            complete_experiment(result, parent)
        complete_tray({"status": "harvested", "completed_on": "2026-12-09", "harvest_grams": "123.5", "final_germination": "90"}, first, self.user)
        complete_tray({"status": "wasted", "completed_on": "2026-12-09", "waste_reason": "mold"}, second, self.user)
        with self.assertRaises(ResearchValidationError):
            complete_tray({"status": "harvested", "completed_on": "2026-12-09", "harvest_grams": 1}, first, self.user)
        saved = complete_experiment(result, parent)
        self.assertEqual(saved.status, "completed")
        first.refresh_from_db()
        self.assertEqual(first.growing_days, 8)
        with self.assertRaises(ResearchValidationError):
            create_testing_trays(self.tray_data(experiment=parent.pk), self.user)
        self.assertFalse(Harvest.objects.exists())
        self.assertFalse(BulkHarvest.objects.exists())

    def test_completion_validation_and_inconclusive_outcome(self):
        """Reject incompatible dates/weights and preserve an explicit inconclusive result."""
        tray = create_testing_trays(self.tray_data(), self.user)[0]
        for data in [{"status": "harvested", "completed_on": "2026-12-02"},
                     {"status": "wasted", "completed_on": "2026-12-02", "harvest_grams": 20, "waste_reason": "mold"},
                     {"status": "wasted", "completed_on": "2026-11-30", "waste_reason": "unknown"}]:
            with self.assertRaises(ResearchValidationError):
                complete_tray(data, tray, self.user)
        parent = self.experiment()
        saved = complete_experiment({"completed_on": "2026-12-02", "outcome": "inconclusive"}, parent)
        self.assertEqual(saved.outcome, "inconclusive")

    def test_materials_and_outcomes_do_not_change_commercial_analytics(self):
        """Count R&D inputs once in their own panel, retaining unchanged commercial totals."""
        filters = {"start": self.start, "end": date(2026, 12, 20), "group": "week"}
        commercial = Tray.objects.create(name=self.crop, medium=self.medium, seeds_weight=23, medium_weight=3000,
                                         start=datetime(2026, 12, 1, tzinfo=BEIRUT))
        Harvest.objects.create(tray=commercial, date=date(2026, 12, 10), output=150)
        before = production_dashboard(filters)["summary"]
        research_trays = create_testing_trays(self.tray_data(tray_count=2, seed_grams="12.5", medium_ml="1000", medium=self.medium.pk), self.user)
        complete_tray({"status": "harvested", "completed_on": "2026-12-10", "harvest_grams": 100}, research_trays[0], self.user)
        complete_tray({"status": "wasted", "completed_on": "2026-12-10", "waste_reason": "mold"}, research_trays[1], self.user)
        create_testing_trays(self.tray_data(), self.user)
        totals = research_materials({}, self.start, date(2026, 12, 20))
        self.assertEqual((totals["trays"], totals["seeds"], totals["medium"], totals["unknown_seeds"]), (3, 25, 2000, 1))
        after = production_dashboard(filters)
        self.assertEqual(after["summary"], before)
        self.assertEqual(after["research_materials"]["seeds"], 25)
        self.assertEqual(research_materials({}, date(2026, 12, 2), date(2026, 12, 3))["trays"], 0)

    def test_experiment_identity_is_preserved_after_trays_exist(self):
        """Reject start-date changes that would rewrite an established experiment context."""
        parent = self.experiment()
        create_testing_trays(self.tray_data(experiment=parent.pk), self.user)
        with self.assertRaises(ResearchValidationError):
            save_experiment({"name": parent.name, "crop": self.crop.pk, "start_date": "2026-12-02", "status": "active"}, parent)

    def test_completed_results_can_be_reviewed_without_reopening_dates(self):
        """Allow later findings and verify filtered dashboard outcome counts reflect them."""
        parent = self.experiment()
        complete_experiment({"completed_on": "2026-12-10", "outcome": "inconclusive"}, parent)
        revised = save_experiment_results({"outcome": "unsuccessful", "conclusion": "Repeat with improved ventilation"}, parent)
        self.assertEqual((revised.start_date, revised.completed_on, revised.status), (self.start, date(2026, 12, 10), "completed"))
        context = dashboard_context({"objective": "germination", "status": "completed", "crop": self.crop})
        self.assertEqual(context["counts"]["unsuccessful"], 1)
        self.assertEqual(context["counts"]["inconclusive"], 0)

    def test_authenticated_routes_csrf_invalid_filters_and_bounded_queries(self):
        """Check page rendering/access and dashboard query count independently of tray count."""
        parent = self.experiment()
        tray = create_testing_trays(self.tray_data(experiment=parent.pk, tray_count=4), self.user)[0]
        for url in [reverse("research"), parent.get_absolute_url(), tray.get_absolute_url(),
                    reverse("research-compare", args=[parent.pk]), reverse("research-entry-new", args=[tray.pk])]:
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.assertEqual(self.client.get(reverse("research"), {"start": "2026-12-10", "end": "2026-12-01"}).status_code, 400)
        self.assertEqual(self.client.get(reverse("research-tray-new"), {"experiment": "invalid"}).status_code, 404)
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(reverse("research"))
        self.assertLess(len(queries), 20)
        self.assertContains(response, "R&amp;D")
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.user)
        self.assertEqual(csrf_client.post(reverse("research-entry-delete", args=[tray.entries.first().pk])).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(tray.get_absolute_url()).status_code, 302)
