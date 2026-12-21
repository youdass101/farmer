"""Waste entry, historical preservation, period rules and read-only page contracts."""
from datetime import date
from unittest.mock import patch
import json

from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from .analytics import BEIRUT, bucket_start, period_dates, previous_period, waste_dashboard, waste_summary
from .dfunctions.bulkharvest import BulkHarvestValidationError, create_bulk_harvest
from .forms import AnalyticsFilterForm
from .models import BulkHarvest, Harvest, Medium, Plant, Tray, User


class PeriodTests(SimpleTestCase):
    def test_saturday_friday_weeks_and_month_year_boundaries(self):
        """Pass fixed dates into period helpers; assert Saturday weeks and complete prior periods."""
        today = date(2026, 12, 21)
        self.assertEqual(period_dates("this_week", today), (date(2026, 12, 19), today))
        self.assertEqual(period_dates("last_week", today), (date(2026, 12, 12), date(2026, 12, 18)))
        self.assertEqual(period_dates("last_month", date(2026, 1, 3)), (date(2025, 12, 1), date(2025, 12, 31)))
        self.assertEqual(period_dates("last_year", today), (date(2025, 1, 1), date(2025, 12, 31)))
        self.assertEqual(bucket_start(date(2026, 12, 25), "week"), date(2026, 12, 19))

    def test_previous_period_uses_inclusive_equal_days(self):
        """Assert the comparison helper includes both endpoints when calculating the previous span."""
        self.assertEqual(previous_period(date(2026, 3, 1), date(2026, 3, 7)), (date(2026, 2, 22), date(2026, 2, 28)))

    def test_remaining_presets(self):
        """Check today/last-seven/month/year presets against an explicit clock date."""
        today = date(2026, 12, 21)
        expected = {"today": (today, today), "last_7": (date(2026, 12, 15), today),
                    "this_month": (date(2026, 12, 1), today), "this_year": (date(2026, 1, 1), today)}
        for period, result in expected.items():
            self.assertEqual(period_dates(period, today), result)


class AnalyticsTestCase(TestCase):
    def setUp(self):
        """Create the shared synthetic crop, medium, user and ten original-input trays in the test DB."""
        self.user = User.objects.create_user(username="analytics-user")
        self.client.force_login(self.user)
        self.crop = Plant.objects.create(name="Rambo radish", seeds=23, medium_weight=3000,
                                         pressure=1, blackout=1, harvest=9, packweight=50)
        self.medium = Medium.objects.create(name="Coco", coco=100, soil=0)
        self.trays = [Tray.objects.create(name=self.crop, medium=self.medium, start=timezone.datetime(
            2026, 6, 1, 0, tzinfo=BEIRUT), seeds_weight=23, medium_weight=3000) for _ in range(10)]
        self.filters = {"start": date(2026, 6, 1), "end": date(2026, 6, 30), "group": "week"}

    def data(self, **overrides):
        """Return a reference harvest POST dict; keyword overrides supply invalid or alternate cases."""
        values = {"id": str([tray.pk for tray in self.trays]), "Trays": 10, "wasted_trays": 2,
                  "PacksQtt": 20, "MixWeight": 0, "Harvestdate_year": 2026,
                  "Harvestdate_month": 6, "Harvestdate_day": 10}
        values.update(overrides)
        return values


class WasteTests(AnalyticsTestCase):
    def test_reference_waste_and_historical_materials(self):
        """Submit the reference batch, change crop defaults, then verify waste still uses stored tray inputs."""
        bulk = create_bulk_harvest(self.data(waste_reason="mold", waste_notes="Shelf 2"))
        self.crop.seeds = 99
        self.crop.medium_weight = 9000
        self.crop.packweight = 70
        self.crop.save()
        summary = waste_summary(self.filters, self.filters["start"], self.filters["end"])
        self.assertEqual((summary["trays"], summary["rate"], summary["seeds"], summary["growing_medium"]), (2, 20, 46, 6000))
        self.assertEqual(summary["top_reason"], "Mold or fungal contamination")
        self.assertEqual(summary["rows"][0]["notes"], "Shelf 2")
        bulk.refresh_from_db()
        self.assertEqual((bulk.PacksWeight, bulk.SeedsWeightPacks, bulk.MediumWeightpacks), (1000, 184, 24000))
        self.assertTrue(bulk.waste_recorded)

    def test_multiple_reasons_reconcile_and_filter_denominator_is_all_completed(self):
        """Save one tray per reason; assert reason filtering narrows waste but retains all completed trays."""
        create_bulk_harvest(self.data(waste_breakdown=json.dumps([
            {"reason": "mold", "quantity": 1, "notes": "Shelf 1"},
            {"reason": "germination", "quantity": 1, "notes": "Shelf 2"},
        ])))
        result = waste_dashboard({**self.filters, "reason": "mold"})
        self.assertEqual((result["summary"]["trays"], result["summary"]["rate"]), (1, 10))
        self.assertEqual(result["summary"]["seeds"], 23)
        self.assertEqual(result["details"][0]["notes"], "Shelf 1")

    def test_invalid_breakdowns_never_write_partial_harvests(self):
        """Submit malformed reason allocations; assert validation errors leave all production tables unchanged."""
        cases = [[{"reason": "mold", "quantity": 1}], [{"reason": "mold", "quantity": 2.5}],
                 [{"reason": "invalid", "quantity": 2}], [{"reason": "mold", "quantity": -2}],
                 {"reason": "mold", "quantity": 2}, [False],
                 [{"reason": "other", "quantity": 2, "notes": "a" * 2001}]]
        for breakdown in cases:
            with self.subTest(breakdown=breakdown), self.assertRaises(BulkHarvestValidationError):
                create_bulk_harvest(self.data(waste_breakdown=json.dumps(breakdown)))
        self.assertFalse(BulkHarvest.objects.exists())
        self.assertFalse(Harvest.objects.exists())
        self.assertFalse(Tray.objects.filter(wasted_in__isnull=False).exists())

    def test_fully_wasted_and_optional_unknown_reason(self):
        """Submit ten wasted trays with no yield; assert 100 percent waste and Unknown reason."""
        create_bulk_harvest(self.data(wasted_trays=10, PacksQtt=0))
        result = waste_dashboard(self.filters)
        self.assertEqual((result["summary"]["trays"], result["summary"]["rate"]), (10, 100))
        self.assertEqual(result["top_reason"], "Unknown")
        self.assertFalse(Harvest.objects.exists())

    def test_zero_waste_is_recorded_and_empty_denominator_is_not_zero(self):
        """Contrast a known zero-waste harvest with a period lacking completed-tray evidence."""
        bulk = create_bulk_harvest(self.data(wasted_trays=0))
        self.assertTrue(bulk.waste_recorded)
        result = waste_dashboard(self.filters)
        self.assertEqual(result["summary"]["rate"], 0)
        empty = waste_dashboard({**self.filters, "start": date(2025, 1, 1), "end": date(2025, 1, 2)})
        self.assertIsNone(empty["summary"]["rate"])

    def test_legacy_absence_is_not_a_confirmed_zero(self):
        """Mark historical coverage unknown; assert the Waste page warns instead of claiming confirmed zero."""
        bulk = create_bulk_harvest(self.data(wasted_trays=0))
        BulkHarvest.objects.filter(pk=bulk.pk).update(waste_recorded=False)
        response = self.client.get(reverse("waste"), {"period": "custom", "start": "2026-06-01", "end": "2026-06-30"})
        self.assertContains(response, "zero recorded waste does not confirm zero historical loss")

    def test_waste_date_takes_precedence_over_batch_date(self):
        """Give waste its own date outside the period; assert the batch date does not count it again."""
        create_bulk_harvest(self.data())
        Tray.objects.filter(wasted_in__isnull=False).update(wasted_on=date(2026, 7, 1))
        self.assertEqual(waste_dashboard(self.filters)["summary"]["trays"], 0)

    def test_replayed_bulk_harvest_is_rejected(self):
        """Repeat a completed selection; assert no second batch or duplicate harvests can be created."""
        create_bulk_harvest(self.data())
        with self.assertRaises(BulkHarvestValidationError):
            create_bulk_harvest(self.data())
        self.assertEqual(BulkHarvest.objects.count(), 1)

    def test_undo_releases_trays_and_clears_reason(self):
        """Delete the synthetic batch through the report view; verify tray links and reason metadata reset."""
        bulk = create_bulk_harvest(self.data(waste_reason="mold"))
        self.client.post(reverse("report"), {"type": "delete", "id": bulk.pk})
        self.assertFalse(Tray.objects.filter(wasted_in__isnull=False).exists())
        self.assertFalse(Tray.objects.exclude(waste_reason="unknown").exists())

    def test_page_authentication_errors_pagination_and_escaping(self):
        """Exercise the Waste route; verify login, invalid-filter responses, pagination fallback and safe notes."""
        create_bulk_harvest(self.data(waste_notes="<script>alert(1)</script>"))
        url = reverse("waste")
        response = self.client.get(url, {"period": "custom", "start": "2026-06-01", "end": "2026-06-30", "page": "invalid"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "&lt;script&gt;alert(1)&lt;/script&gt;")
        self.assertContains(response, "analytics-chart-data")
        self.assertEqual(self.client.get(url, {"period": "custom", "start": "2026-07-01", "end": "2026-06-01"}).status_code, 400)
        self.assertEqual(self.client.get(url, {"crop": "invalid"}).status_code, 400)
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)

    def test_filter_boundaries_and_real_pagination(self):
        """Reject unsupported date bounds and verify 52 detail groups paginate with filters preserved."""
        for start, end in [("0001-01-01", "0001-01-02"), ("2026-01-01", "9999-12-31")]:
            response = self.client.get(reverse("waste"), {"period": "custom", "start": start, "end": end})
            self.assertEqual(response.status_code, 400)
        # Distinct notes keep detail groups distinct; pagination must preserve filters.
        Tray.objects.filter(pk=self.trays[0].pk).update(wasted_on=date(2026, 6, 2), waste_notes="First")
        for index in range(51):
            tray = Tray.objects.create(name=self.crop, medium=self.medium, start=self.trays[0].start,
                                       seeds_weight=23, medium_weight=3000)
            Tray.objects.filter(pk=tray.pk).update(wasted_on=date(2026, 6, 2), waste_notes=f"Detail {index}")
        response = self.client.get(reverse("waste"), {"period": "custom", "start": "2026-06-01", "end": "2026-06-30", "page": 2})
        self.assertEqual(len(response.context["details_page"]), 2)
        self.assertEqual(response.context["details_page"].paginator.count, 52)
        self.assertContains(response, "start=2026-06-01")
