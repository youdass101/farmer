"""Weighted production metrics, event-date boundaries and dashboard query bounds."""
from datetime import date, datetime, timezone as dt_timezone
from unittest.mock import patch

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from .analytics import BEIRUT, live_snapshot, production_dashboard, production_summary
from .dfunctions.bulkharvest import create_bulk_harvest
from .models import Harvest, Tray
from .test_waste_analytics import AnalyticsTestCase


class ProductionTests(AnalyticsTestCase):
    def test_reference_example_uses_totals_and_completed_denominators(self):
        """Submit the ten-tray reference case; verify whole counts, weighted ratios and historical material totals."""
        create_bulk_harvest(self.data())
        result = production_dashboard(self.filters)
        summary = result["summary"]
        expected = {"seeded": 10, "harvested": 8, "wasted": 2, "completed": 10,
                    "packs": 20, "yield": 1000, "seeds": 230, "growing_medium": 30000,
                    "harvested_seeds": 184, "harvested_medium": 24000,
                    "wasted_seeds": 46, "wasted_medium": 6000, "rate": 20,
                    "packs_per_harvested": 2.5, "effective_packs": 2,
                    "yield_per_harvested": 125, "effective_yield": 100,
                    "duration": 9, "seeds_per_tray": 23, "medium_per_tray": 3000}
        for key, value in expected.items():
            self.assertEqual(summary[key], value, key)
        self.assertAlmostEqual(summary["yield_per_seed"], 1000 / 184)
        self.assertAlmostEqual(summary["yield_per_liter"], 1000 / 24)
        self.assertEqual(result["crops"][0]["effective_packs"], 2)
        self.assertEqual(result["unreconciled_batches"], 0)

    def test_event_dates_and_matched_yield_input_denominator(self):
        """Compare seeding-only and harvest-only dates; ensure yield efficiency uses harvested-tray inputs."""
        create_bulk_harvest(self.data())
        seeded, _, _ = production_summary(self.filters, date(2026, 6, 1), date(2026, 6, 1), "day")
        completed, _, _ = production_summary(self.filters, date(2026, 6, 10), date(2026, 6, 10), "day")
        self.assertEqual((seeded["seeded"], seeded["seeds"], seeded["harvested"]), (10, 230, 0))
        self.assertEqual((completed["seeded"], completed["seeds"], completed["harvested"]), (0, 0, 8))
        self.assertAlmostEqual(completed["yield_per_seed"], 1000 / 184)

    def test_weighted_duration_and_standalone_yield_count_once(self):
        """Add a standalone harvest; verify its yield is added once and growing duration is tray-weighted."""
        create_bulk_harvest(self.data())
        tray = Tray.objects.create(name=self.crop, medium=self.medium,
                                   start=datetime(2026, 6, 1, tzinfo=BEIRUT), seeds_weight=2, medium_weight=200)
        Harvest.objects.create(tray=tray, date=date(2026, 6, 8), output=300)
        current, _, _ = production_summary(self.filters, self.filters["start"], self.filters["end"], "month")
        self.assertEqual(current["yield"], 1300)
        self.assertAlmostEqual(current["duration"], (8 * 9 + 7) / 9)
        self.assertAlmostEqual(current["packs_per_harvested"], 20 / 9)

    def test_empty_and_fully_wasted_batches(self):
        """Verify undefined ratios for empty periods and valid zero-output ratios for fully wasted batches."""
        empty = production_dashboard({**self.filters, "start": date(2025, 1, 1), "end": date(2025, 1, 3)})
        self.assertIsNone(empty["summary"]["rate"])
        self.assertIsNone(empty["summary"]["effective_packs"])
        create_bulk_harvest(self.data(wasted_trays=10, PacksQtt=0))
        current = production_dashboard(self.filters)["summary"]
        self.assertEqual((current["rate"], current["effective_packs"], current["effective_yield"]), (100, 0, 0))
        self.assertIsNone(current["packs_per_harvested"])

    def test_beirut_midnight_boundary_and_dst(self):
        """Seed near UTC midnight; assert the record belongs to its Beirut-local date."""
        Tray.objects.create(name=self.crop, medium=self.medium,
                            start=datetime(2026, 6, 30, 22, 30, tzinfo=dt_timezone.utc), seeds_weight=5, medium_weight=50)
        june, _, _ = production_summary(self.filters, date(2026, 6, 1), date(2026, 6, 30), "day")
        july, _, _ = production_summary(self.filters, date(2026, 7, 1), date(2026, 7, 1), "day")
        self.assertEqual((june["seeded"], july["seeded"]), (10, 1))
        self.assertEqual(july["seeds"], 5)

    def test_live_snapshot_ignores_historical_dates_but_excludes_future_seeding(self):
        """Freeze the business date; assert current due/overdue windows exclude trays not yet seeded."""
        for tray, day in zip(self.trays[:4], [1, 10, 17, 25]):
            tray.start = datetime(2026, 12, day, tzinfo=BEIRUT)
            tray.save()
        with patch("farmer.analytics.today_local", return_value=date(2026, 12, 19)):
            live = live_snapshot(self.filters)
        self.assertEqual(live["active"], 9)
        self.assertEqual(live["due"], 1)
        self.assertEqual(live["overdue"], 7)
        self.assertEqual(live["next_7"], 2)

    def test_crop_medium_filters_and_historical_snapshots(self):
        """Change crop settings after harvest; assert scoped historical inputs and recorded output are preserved."""
        bulk = create_bulk_harvest(self.data())
        self.crop.packweight = 100
        self.crop.seeds = 100
        self.crop.medium_weight = 10000
        self.crop.save()
        current = production_dashboard({**self.filters, "crop": self.crop, "medium": self.medium})["summary"]
        bulk.refresh_from_db()
        self.assertEqual((current["yield"], current["seeds"], current["growing_medium"]), (1000, 230, 30000))
        self.assertEqual(bulk.PacksWeight, 1000)

    def test_query_count_is_bounded_and_pages_render_all_tabs(self):
        """Capture dashboard queries and render the route; assert bounded DB reads and all requested tab contracts."""
        create_bulk_harvest(self.data())
        with CaptureQueriesContext(connection) as captured:
            production_dashboard(self.filters)
        self.assertLessEqual(len(captured), 14)
        response = self.client.get(reverse("analytics"), {"period": "custom", "start": "2026-06-01",
                                                            "end": "2026-06-30", "crop": self.crop.pk})
        self.assertEqual(response.status_code, 200)
        for text in ["Historical trends", "Effective packs / completed tray", "Yield / seed (g/g)",
                     "Live snapshot", "crop-chart-data", "history-chart-data"]:
            self.assertContains(response, text)
        self.assertNotContains(response, "Material consumption</a>")

    def test_previous_daily_values_align_with_current_period(self):
        """Place a prior-period event; assert the historical chart aligns it by elapsed calendar days."""
        tray = self.trays[0]
        Harvest.objects.create(tray=tray, date=date(2026, 5, 3), output=250)
        result = production_dashboard({**self.filters, "group": "day"})
        history = next(chart for chart in result["history_charts"] if chart["title"] == "Recorded harvest yield")
        self.assertEqual(sum(history["series"][1]["values"]), 250)
        self.assertEqual(history["series"][1]["values"][1], 250)

    def test_month_and_year_grouping_and_undefined_trend_denominators(self):
        """Check monthly/yearly labels and ensure absent growing-duration observations stay null."""
        create_bulk_harvest(self.data())
        for grouping, expected_label in [("month", "2026-06-01"), ("year", "2026-01-01")]:
            result = production_dashboard({**self.filters, "group": grouping})
            chart = result["history_charts"][0]
            self.assertEqual(chart["labels"], [expected_label])
            self.assertEqual(chart["series"][0]["values"], [10])
        empty = production_dashboard({**self.filters, "start": date(2025, 1, 1), "end": date(2025, 1, 2), "group": "day"})
        duration = next(chart for chart in empty["history_charts"] if chart["title"] == "Growing duration")
        self.assertEqual(duration["series"][0]["values"], [None, None])
