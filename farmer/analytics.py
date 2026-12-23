"""Production event metrics. Dates are Beirut-local; business weeks start Saturday.

Connections: AnalyticsFilterForm validates GET values; analytics_views calls the
two dashboard builders; templates render their context; analytics.js consumes
only the chart dictionaries serialized by analytics_charts.html.

Filter contract: start/end are inclusive datetime.date values; group is one of
GROUPS; crop/medium are optional model objects or primary keys; reason is an
optional Tray.WasteReason code and applies to Waste analytics only.
Raw quantities use seed/yield grams, growing-medium milliliters, whole counts
and elapsed days. Presentation helpers may convert display units to kg/L.
Functions here read records but never create/update/delete them. Builders return
Python dictionaries (including dates), not HttpResponse or serialized JSON.

Waste rate uses resolved trays (harvested + wasted), not seeded cohorts. Seed and
medium consumption belong to the seeding date. Yield/pack metrics belong to the
harvest date. Stored bulk yield is counted once, with standalone harvests added.
"""
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.db.models import Count, F, Q, Sum
from django.db.models.functions import Coalesce, TruncDate
from django.utils import timezone

from .models import BulkHarvest, Harvest, Plant, Tray

BEIRUT = ZoneInfo("Asia/Beirut")
PERIODS = [
    ("today", "Today"), ("last_7", "Last 7 days"), ("this_week", "This week"),
    ("last_week", "Last week"), ("this_month", "This month"), ("last_month", "Last month"),
    ("this_year", "This year"), ("last_year", "Last year"), ("custom", "Custom dates"),
]
GROUPS = [("day", "Day"), ("week", "Week"), ("month", "Month"), ("year", "Year")]


def local_date(value):
    """Convert a datetime to a Beirut calendar date.

    Takes an aware or already-local naive datetime; returns datetime.date.
    Used by active-batch presentation in dfunctions/edititems.py. No DB access."""
    if timezone.is_aware(value):
        return timezone.localtime(value, BEIRUT).date()
    return value.date()


def today_local():
    """Return today's Beirut date for filter presets and the live snapshot.

    Takes no arguments; returns datetime.date without reading or writing records."""
    return timezone.localdate(timezone=BEIRUT)


def week_start(day):
    """Take a calendar date and return its business week's Saturday.

    Shared by preset filters and historical bucket labels; no database access."""
    return day - timedelta(days=(day.weekday() - 5) % 7)


def period_dates(period, today=None):
    """Resolve a preset code into inclusive (start_date, end_date).

    Called by AnalyticsFilterForm.clean(). Optional today overrides the local
    clock for deterministic tests. Current periods are to-date; past periods
    are complete. Custom dates are validated by the form, not resolved here.
    Raises KeyError for a code outside PERIODS; performs no database queries."""
    today = today or today_local()
    month = today.replace(day=1)
    previous_month_end = month - timedelta(days=1)
    starts = {
        "today": (today, today), "last_7": (today - timedelta(days=6), today),
        "this_week": (week_start(today), today),
        "last_week": (week_start(today) - timedelta(days=7), week_start(today) - timedelta(days=1)),
        "this_month": (month, today),
        "last_month": (previous_month_end.replace(day=1), previous_month_end),
        "this_year": (today.replace(month=1, day=1), today),
        "last_year": (date(today.year - 1, 1, 1), date(today.year - 1, 12, 31)),
    }
    return starts[period]


def previous_period(start, end):
    """Take inclusive dates and return the prior equal-length date pair.

    Used by both dashboards and filter validation. Comparisons are calendar-day
    spans, not necessarily the preceding calendar month. Boundary underflow
    raises OverflowError, which AnalyticsFilterForm converts to a form error."""
    days = (end - start).days + 1
    return start - timedelta(days=days), start - timedelta(days=1)


def bucket_start(day, grouping):
    """Take an event date/grouping code and return its bucket's start date.

    Grouping is day, week, month or year, validated by AnalyticsFilterForm.
    Weekly labels use Saturday and can precede the selected range's start."""
    if grouping == "week":
        return week_start(day)
    if grouping == "month":
        return day.replace(day=1)
    if grouping == "year":
        return day.replace(month=1, day=1)
    return day


def buckets(start, end, grouping):
    """Yield ordered date labels covering an inclusive range and grouping.

    Both dashboard builders use these labels to retain buckets with no events.
    Produces dates only; event filtering happens separately in database queries."""
    current = bucket_start(start, grouping)
    while current <= end:
        yield current
        if grouping == "year":
            if current.year == date.max.year:
                break
            current = date(current.year + 1, 1, 1)
        elif grouping == "month":
            if current.year == date.max.year and current.month == 12:
                break
            current = date(current.year + current.month // 12, current.month % 12 + 1, 1)
        else:
            step = timedelta(days=7 if grouping == "week" else 1)
            if current > date.max - step:
                break
            current += step


def percentage(wasted, harvested):
    """Take wasted/harvested counts and return waste percent or None.

    Completed trays are the sum of both counts. None means no denominator and
    is rendered as a dash; a known zero numerator remains numeric zero."""
    return 100 * wasted / (wasted + harvested) if wasted + harvested else None


def change(current, previous):
    """Take numeric current/prior totals and return relative percent change.

    Used by metric_cards(). Returns None for a zero prior baseline; it is not
    the absolute percentage-point difference shown by comparisons()."""
    if previous == 0:
        return None
    return (current - previous) / abs(previous) * 100


def scoped_trays(filters):
    """Return a lazy Tray QuerySet restricted by crop and growing medium.

    Takes the shared validated filters dict; crop/medium may be model objects
    or primary keys. Does not apply dates because seeding, harvest and waste
    use different event dates. Used by both dashboards; never writes data."""
    trays = Tray.objects.all()
    if filters.get("crop"):
        trays = trays.filter(name=filters["crop"])
    if filters.get("medium"):
        trays = trays.filter(medium=filters["medium"])
    return trays


def waste_rows(filters, start, end):
    """Return grouped waste records with original tray material quantities.

    Takes validated filters plus inclusive date bounds. Optional reason narrows
    the rows. Queries Tray joined to Plant, Medium and BulkHarvest; a separate
    wasted_on date takes precedence over the linked batch's Harvestdate.
    Returns dicts containing date, crop/id, medium/id, reason/code, notes, bulk
    id, whole trays, seeds in g and growing_medium in mL. These rows feed waste
    totals, charts, paginated details and production completed-tray totals."""
    trays = scoped_trays(filters).filter(
        Q(wasted_on__range=(start, end))
        | Q(wasted_on__isnull=True, wasted_in__Harvestdate__range=(start, end)),
    )
    if filters.get("reason"):
        trays = trays.filter(waste_reason=filters["reason"])
    grouped = trays.annotate(date=Coalesce("wasted_on", "wasted_in__Harvestdate")).values(
        "date", "name__name", "name_id", "medium__name", "medium_id", "waste_reason", "waste_notes", "wasted_in_id",
    ).annotate(trays=Count("pk"), seeds=Sum("seeds_weight"), growing_medium=Sum("medium_weight"))
    reasons = dict(Tray.WasteReason.choices)
    return [{"date": row["date"], "crop": row["name__name"], "crop_id": row["name_id"],
             "medium": row["medium__name"], "medium_id": row["medium_id"],
             "reason_code": row["waste_reason"], "reason": reasons.get(row["waste_reason"], "Unknown"),
             "notes": row["waste_notes"], "bulk": row["wasted_in_id"], "trays": row["trays"],
             "seeds": row["seeds"], "growing_medium": row["growing_medium"]}
            for row in grouped.order_by("date", "wasted_in_id")]


def harvested_counts(filters, start, end):
    """Return Counter[crop_id] of actual harvested trays within dates.

    Takes crop/medium filters and inclusive harvest-date bounds. Queries Harvest
    through its unique Tray relationship. Waste reasons do not restrict this
    denominator; waste_summary uses it alongside all recorded wasted trays."""
    # A reason restricts the numerator; all resolved trays remain in its denominator.
    counts = Counter()
    harvests = Harvest.objects.filter(tray__in=scoped_trays(filters), date__range=(start, end))
    for row in harvests.values("tray__name_id").annotate(total=Count("pk")):
        counts[row["tray__name_id"]] = row["total"]
    return counts


def waste_summary(filters, start, end):
    """Return raw waste totals, per-crop rows, reasons and grouped details.

    Takes validated filters and inclusive dates; reads waste_rows and harvested
    counts. Seeds stay in g, medium in mL, rates in percent. A reason filter
    narrows only the numerator, retaining all completed trays as denominator.
    Used twice by waste_dashboard for current/prior periods; no writes occur."""
    rows = waste_rows(filters, start, end)
    all_filters = {**filters, "reason": ""}
    all_waste = waste_rows(all_filters, start, end) if filters.get("reason") else rows
    harvested = harvested_counts(filters, start, end)
    by_crop = {}
    for row in rows:
        crop = by_crop.setdefault(row["crop_id"], {"crop": row["crop"], "trays": 0, "seeds": 0, "growing_medium": 0})
        for key in ("trays", "seeds", "growing_medium"):
            crop[key] += row[key]
    for plant in Plant.objects.filter(pk__in=harvested).values("pk", "name"):
        by_crop.setdefault(plant["pk"], {"crop": plant["name"], "trays": 0, "seeds": 0, "growing_medium": 0})
    all_waste_counts = Counter()
    for row in all_waste:
        all_waste_counts[row["crop_id"]] += row["trays"]
    for pk, row in by_crop.items():
        denominator = harvested[pk] + all_waste_counts[pk]
        row["rate"] = row["trays"] / denominator * 100 if denominator else None
    reasons = Counter()
    for row in rows:
        reasons[row["reason"]] += row["trays"]
    count = sum(row["trays"] for row in rows)
    denominator = sum(harvested.values()) + sum(all_waste_counts.values())
    return {
        "rows": rows, "trays": count,
        "rate": count / denominator * 100 if denominator else None,
        "seeds": sum(row["seeds"] for row in rows),
        "growing_medium": sum(row["growing_medium"] for row in rows),
        "weekly_average": count * 7 / ((end - start).days + 1),
        "top_crop": max(by_crop.values(), key=lambda row: row["trays"])["crop"] if count else "No recorded waste",
        "top_reason": reasons.most_common(1)[0][0] if reasons else "No recorded waste",
        "crops": sorted(by_crop.values(), key=lambda row: (-row["trays"], row["crop"])),
        "reasons": reasons,
    }


def grouped_details(rows):
    """Take waste-row dicts and return merged, newest-first detail rows.

    Rows sharing date, crop, medium, reason, notes and bulk id are combined by
    summing whole trays and original materials. The view paginates this list;
    this helper does not query the database or mutate the supplied rows."""
    details = {}
    for row in rows:
        key = (row["date"], row["crop_id"], row["medium_id"], row["reason_code"], row["notes"], row["bulk"])
        entry = details.setdefault(key, {**row, "trays": 0, "seeds": 0, "growing_medium": 0})
        for field in ("trays", "seeds", "growing_medium"):
            entry[field] += row[field]
    return sorted(details.values(), key=lambda row: (row["date"], row["bulk"] or 0), reverse=True)


def bar_chart(title, labels, values, unit, series_name=None):
    """Build a single-series chart dict from parallel labels and values.

    Takes title/unit strings and an optional legend name. Returns title, labels,
    unit and series[{name, values}], consumed by analytics_charts.html and
    static/Capstone/analytics.js. None values remain missing observations."""
    return {"title": title, "labels": labels, "unit": unit,
            "series": [{"name": series_name or title, "values": values}]}


def display_measure(value, unit):
    """Take a value/unit pair and return a display value/unit pair.

    Converts totals at least 1,000 g/mL into kg/L for metric_cards(). None and
    other units are preserved; raw database/service totals are not changed."""
    if value is not None and abs(value) >= 1000 and unit in {"g", "mL"}:
        return value / 1000, "kg" if unit == "g" else "L"
    return value, unit


def scale_chart(chart):
    """Take a chart dict and return it with a consistent display scale.

    Mutates this presentation dict only: g/mL become kg/L when any series value
    reaches 1,000. All series share the same scale and None remains a gap.
    Called by dashboard chart builders, never on stored model quantities."""
    values = [abs(value) for series in chart["series"] for value in series["values"] if value is not None]
    if values and max(values) >= 1000 and chart["unit"] in {"g", "mL"}:
        chart["unit"] = "kg" if chart["unit"] == "g" else "L"
        chart["series"] = [{**series, "values": [value / 1000 if value is not None else None for value in series["values"]]}
                           for series in chart["series"]]
    return chart


def waste_dashboard(filters):
    """Build the read-only context consumed by analytics_views.waste.

    Takes validated filters with start/end dates, group and optional crop,
    medium/reason. Returns cards, charts, raw summary, grouped details, prior
    dates/comparisons, top crop/reason and historical-coverage warnings.
    The view handles pagination and waste.html renders this context. Database
    access is limited to the shared read-only aggregation helpers."""
    start, end, grouping = filters["start"], filters["end"], filters["group"]
    current = waste_summary(filters, start, end)
    prev_start, prev_end = previous_period(start, end)
    previous = waste_summary(filters, prev_start, prev_end)
    crops = current["crops"]
    dates = list(buckets(start, end, grouping))
    trend = Counter()
    for row in current["rows"]:
        trend[bucket_start(row["date"], grouping)] += row["trays"]
    charts = [
        bar_chart("Waste quantities by crop", [r["crop"] for r in crops], [r["trays"] for r in crops], "trays"),
        bar_chart("Waste rate by crop", [r["crop"] for r in crops], [r["rate"] for r in crops], "%"),
        bar_chart("Waste trend over time", [d.isoformat() for d in dates], [trend[d] for d in dates], "trays"),
        bar_chart("Waste distribution by reason", list(current["reasons"]), list(current["reasons"].values()), "trays"),
        bar_chart("Wasted seeds by crop", [r["crop"] for r in crops], [r["seeds"] for r in crops], "g"),
        bar_chart("Wasted growing medium by crop", [r["crop"] for r in crops], [r["growing_medium"] for r in crops], "mL"),
    ]
    charts[2]["kind"] = "line"
    charts.append(bar_chart("Waste compared with previous period", ["Previous", "Current"], [previous["trays"], current["trays"]], "trays"))
    charts = [scale_chart(chart) for chart in charts]
    cards = [("Total wasted trays", "trays", "trays"), ("Total waste rate", "rate", "%"),
             ("Total wasted seeds", "seeds", "g"), ("Total wasted growing medium", "growing_medium", "mL"),
             ("Average wasted trays per week", "weekly_average", "trays/week")]
    return {"cards": metric_cards(cards, current, previous), "top_crop": current["top_crop"],
            "top_reason": current["top_reason"], "charts": charts,
            "details": grouped_details(current["rows"]), "summary": current,
            "previous_start": prev_start, "previous_end": prev_end,
            "comparisons": comparisons(cards, current, previous),
            "unknown_waste_batches": scoped_bulks(filters, start, end).filter(waste_recorded=False).count()}


def metric_cards(definitions, current, previous):
    """Return display-ready KPI dicts from current and previous totals.

    Definitions are (label, summary_key, raw_unit) triples. Returns label, value,
    display unit and relative change per card for analytics_cards.html.
    Missing denominators stay None; display conversion does not alter totals."""
    cards = []
    for label, key, unit in definitions:
        value, display_unit = display_measure(current[key], unit)
        cards.append({"label": label, "value": value, "unit": display_unit,
                      "change": change(current[key], previous[key]) if current[key] is not None and previous[key] is not None else None})
    return cards


def comparisons(definitions, current, previous):
    """Return comparison-table rows using the supplied metric definitions.

    Takes (label, key, unit) triples and current/prior summary dicts. Produces
    current, previous and absolute delta in raw units, or None when undefined.
    analytics_comparison.html labels rate deltas as percentage points."""
    return [{"label": label, "current": current[key], "previous": previous[key], "unit": unit,
             "delta": current[key] - previous[key] if current[key] is not None and previous[key] is not None else None}
            for label, key, unit in definitions]


def scoped_bulks(filters, start, end):
    """Return a lazy BulkHarvest QuerySet for recorded batch outputs.

    Takes crop/medium filters and inclusive harvest-date bounds. Used by
    production_summary and coverage warnings; waste reason does not filter
    batch production totals. Does not evaluate or modify the QuerySet here."""
    query = BulkHarvest.objects.filter(Harvestdate__range=(start, end))
    if filters.get("crop"):
        query = query.filter(Product=filters["crop"])
    if filters.get("medium"):
        query = query.filter(MediumMix=filters["medium"])
    return query


def safe_ratio(numerator, denominator):
    """Take numeric totals and return numerator/denominator or None.

    Used for weighted crop metrics and historical ratios. Nonpositive
    denominators are undefined; this helper never averages existing averages."""
    return numerator / denominator if denominator > 0 else None


def blank_production():
    """Return fresh zero counters for crop, period or bucket aggregation.

    Takes no input. Keys cover whole-tray/pack counts, yield/seed grams, medium
    milliliters and duration days/counts. production_summary fills these totals
    before finish_production derives any ratios. No shared mutable state or DB."""
    keys = ("seeded", "harvested", "wasted", "packs", "yield", "packs_yield", "mix_yield",
            "seeds", "growing_medium", "harvested_seeds", "harvested_medium",
            "wasted_seeds", "wasted_medium", "duration_days", "duration_count", "invalid_durations")
    return dict.fromkeys(keys, 0)


def finish_production(row):
    """Add weighted performance metrics to a raw production counter dict.

    Takes and mutates a dict from blank_production(), then returns that same
    dict. Adds completed count, rate, duration and per-tray/input ratios. Its
    performance_values order matches the eight trailing crop-performance
    columns in production.html; change both together when adding a column.
    No database access; original yield and material totals remain unchanged."""
    row["completed"] = row["harvested"] + row["wasted"]
    row["rate"] = percentage(row["wasted"], row["harvested"])
    row["duration"] = safe_ratio(row["duration_days"], row["duration_count"])
    row["packs_per_harvested"] = safe_ratio(row["packs"], row["harvested"])
    row["effective_packs"] = safe_ratio(row["packs"], row["completed"])
    row["yield_per_harvested"] = safe_ratio(row["yield"], row["harvested"])
    row["effective_yield"] = safe_ratio(row["yield"], row["completed"])
    row["seeds_per_tray"] = safe_ratio(row["seeds"], row["seeded"])
    row["medium_per_tray"] = safe_ratio(row["growing_medium"], row["seeded"])
    # Yield/input efficiency uses materials of harvested trays in this harvest period,
    # rather than dividing yield by unrelated trays seeded during the same dates.
    row["yield_per_seed"] = safe_ratio(row["yield"], row["harvested_seeds"])
    row["yield_per_liter"] = safe_ratio(row["yield"] * 1000, row["harvested_medium"])
    row["performance_values"] = [row[key] for key in (
        "packs_per_harvested", "effective_packs", "yield_per_harvested", "effective_yield",
        "seeds_per_tray", "medium_per_tray", "yield_per_seed", "yield_per_liter",
    )]
    return row


def production_summary(filters, start, end, grouping):
    """Aggregate event totals and return (summary, crop_rows, trend).

    Takes crop/medium filters, inclusive dates and a grouping code. Reads Tray,
    Harvest, BulkHarvest and shared waste_rows. SQL groups dated events before
    Python accumulates crop/period totals and Counter values keyed by bucket.
    Summary/crop rows include finish_production ratios; trend retains additive
    raw counters so later regrouping can derive properly weighted averages.
    Inputs/outputs use g, mL, whole counts and elapsed days; no writes occur.

    Actual Harvest rows establish tray counts and original inputs. Stored bulk
    output is counted once; only standalone Harvest output is added separately.
    This prevents counting both batch yield and its per-tray allocations."""
    tray_query = scoped_trays(filters)
    # Half-open Beirut-midnight boundaries use the start index and respect DST.
    beginning = datetime.combine(start, time.min, BEIRUT)
    ending = datetime.combine(end + timedelta(days=1), time.min, BEIRUT)
    seeded = tray_query.filter(start__gte=beginning, start__lt=ending).annotate(
        event_date=TruncDate("start", tzinfo=BEIRUT),
    ).values("event_date", "name_id", "name__name").annotate(
        count=Count("pk"), seeds=Sum("seeds_weight"), medium=Sum("medium_weight"),
    )
    harvests = Harvest.objects.filter(tray__in=tray_query, date__range=(start, end)).annotate(
        seeded_date=TruncDate("tray__start", tzinfo=BEIRUT),
    ).values("date", "seeded_date", "tray__name_id", "tray__name__name", "bulkh_id").annotate(
        count=Count("pk"), output=Sum("output"), seeds=Sum("tray__seeds_weight"), medium=Sum("tray__medium_weight"),
    )
    wasted = waste_rows({**filters, "reason": ""}, start, end)
    bulks = scoped_bulks(filters, start, end).values("Harvestdate", "Product_id", "Product__name").annotate(
        packs=Sum("PacksQtt"), packed=Sum("PacksWeight"), mixed=Sum("MixWeight"), loose=Sum("loose_grams"),
    )
    current = blank_production()
    crops = {}
    trend = defaultdict(Counter)

    def add(crop_id, crop_name, day, values):
        """Accumulate one event's values into crop, period and bucket totals.

            Takes crop id/name, event date and additive measure dict. Mutates only
            the enclosing production_summary accumulators; returns None. Ratios
            are calculated after aggregation, not averaged across these groups."""
        row = crops.setdefault(crop_id, {"crop": crop_name or "Deleted crop", "crop_id": crop_id, **blank_production()})
        bucket = bucket_start(day, grouping)
        for key, value in values.items():
            current[key] += value
            row[key] += value
            trend[key][bucket] += value

    for row in seeded:
        add(row["name_id"], row["name__name"], row["event_date"], {
            "seeded": row["count"], "seeds": row["seeds"], "growing_medium": row["medium"],
        })
    for row in harvests:
        duration = (row["date"] - row["seeded_date"]).days
        values = {"harvested": row["count"], "harvested_seeds": row["seeds"], "harvested_medium": row["medium"],
                  "duration_days": duration * row["count"] if duration >= 0 else 0,
                  "duration_count": row["count"] if duration >= 0 else 0,
                  "invalid_durations": row["count"] if duration < 0 else 0}
        if row["bulkh_id"] is None:
            values["yield"] = row["output"]
        add(row["tray__name_id"], row["tray__name__name"], row["date"], values)
    for row in wasted:
        add(row["crop_id"], row["crop"], row["date"], {
            "wasted": row["trays"], "wasted_seeds": row["seeds"], "wasted_medium": row["growing_medium"],
        })
    for row in bulks:
        add(row["Product_id"], row["Product__name"], row["Harvestdate"], {
            "packs": row["packs"], "yield": row["packed"] + row["mixed"] + row["loose"],
            "packs_yield": row["packed"], "mix_yield": row["mixed"],
        })
    return finish_production(current), sorted((finish_production(row) for row in crops.values()), key=lambda row: row["crop"]), trend


def live_snapshot(filters):
    """Return active/upcoming/due/overdue counts for today's production.

    Takes crop/medium filters; deliberately ignores historical date filters.
    Reads unharvested/unwasted trays seeded by today, grouped with current crop
    duration settings. Returns date and whole counts; 7/14-day windows include
    today and overlap. Used only for production.html's live snapshot section."""
    today = today_local()
    tomorrow = datetime.combine(today + timedelta(days=1), time.min, BEIRUT)
    active = scoped_trays(filters).filter(start__lt=tomorrow, harvest__isnull=True,
                                         wasted_on__isnull=True, wasted_in__isnull=True)
    # Aggregate common seeding dates/crop durations instead of loading every tray.
    grouped = active.annotate(seeded_date=TruncDate("start", tzinfo=BEIRUT)).values(
        "seeded_date", "name__harvest",
    ).annotate(count=Count("pk"))
    snapshot = {"date": today, "active": 0, "next_7": 0, "next_14": 0, "due": 0, "overdue": 0}
    for row in grouped:
        target = row["seeded_date"] + timedelta(days=row["name__harvest"])
        snapshot["active"] += row["count"]
        for key, matches in [("next_7", today <= target <= today + timedelta(days=7)),
                             ("next_14", today <= target <= today + timedelta(days=14)),
                             ("due", target == today), ("overdue", target < today)]:
            if matches:
                snapshot[key] += row["count"]
    return snapshot


def trend_value(trend, key, day):
    """Return one historical bucket's additive value or weighted ratio.

    Takes raw Counter mappings, a metric key and bucket date. Rate/duration/
    efficiency keys derive from underlying counts; missing denominators return
    None. historical_charts calls this for current and aligned prior data."""
    if key == "rate":
        return percentage(trend["wasted"][day], trend["harvested"][day])
    if key == "duration":
        return safe_ratio(trend["duration_days"][day], trend["duration_count"][day])
    if key in {"effective_yield", "effective_packs"}:
        return safe_ratio(trend["yield" if key == "effective_yield" else "packs"][day],
                          trend["harvested"][day] + trend["wasted"][day])
    return trend[key][day]


def historical_charts(dates, current, previous):
    """Return historical chart payloads for current/aligned prior events.

    Takes ordered date labels and two raw trend mappings from the production
    builder. Produces line chart dicts with matching labels, legend series and
    consistent units for analytics_charts.html/analytics.js. It does not query
    data or realign dates itself; production_dashboard owns that alignment."""
    labels = [day.isoformat() for day in dates]
    charts = [{"title": "Trays seeded, harvested and wasted", "kind": "line", "labels": labels, "unit": "trays",
               "series": [{"name": name.title(), "values": [current[name][d] for d in dates]}
                          for name in ("seeded", "harvested", "wasted")]}]
    definitions = [("packs", "Packs produced", "packs"), ("yield", "Recorded harvest yield", "g"),
                   ("wasted", "Waste quantities", "trays"), ("rate", "Waste percentage", "%"),
                   ("seeds", "Seed consumption", "g"), ("growing_medium", "Growing-medium consumption", "mL"),
                   ("duration", "Growing duration", "days"),
                   ("effective_yield", "Production efficiency · yield per completed tray", "g/tray"),
                   ("effective_packs", "Production efficiency · packs per completed tray", "packs/tray")]
    for key, title, unit in definitions:
        charts.append({"title": title, "kind": "line", "labels": labels, "unit": unit,
                       "series": [{"name": "Current period", "values": [trend_value(current, key, d) for d in dates]},
                                  {"name": "Previous period (aligned)", "values": [trend_value(previous, key, d) for d in dates]}]})
    return [scale_chart(chart) for chart in charts]


def production_dashboard(filters):
    """Build context for all three production analytics tabs.

    Takes validated filters with dates/grouping and optional crop/medium.
    Returns cards, crop metrics, overview/history chart lists, live snapshot,
    raw summary, comparison rows/dates and historical data-quality counts.
    Reads production_summary twice; shifts prior daily events before grouping
    so equivalent elapsed dates align without averaging already-derived ratios.
    analytics_views.analytics passes this context to production.html. No writes."""
    start, end, grouping = filters["start"], filters["end"], filters["group"]
    prev_start, prev_end = previous_period(start, end)
    current, crops, trend = production_summary(filters, start, end, grouping)
    previous, _, previous_daily = production_summary(filters, prev_start, prev_end, "day")
    aligned_previous = defaultdict(Counter)
    shift = timedelta(days=(end - start).days + 1)
    for key, values in previous_daily.items():
        for day, value in values.items():
            aligned_previous[key][bucket_start(day + shift, grouping)] += value
    definitions = [("Total trays seeded", "seeded", "trays"), ("Total trays harvested", "harvested", "trays"),
                   ("Total trays wasted", "wasted", "trays"), ("Total packs produced", "packs", "packs"),
                   ("Total recorded harvest yield", "yield", "g"), ("Yield used for packs", "packs_yield", "g"),
                   ("Yield used for mixes", "mix_yield", "g"), ("Total seeds consumed", "seeds", "g"),
                   ("Total growing medium consumed", "growing_medium", "mL"), ("Overall waste rate", "rate", "%"),
                   ("Average growing duration", "duration", "days")]
    charts = historical_charts(list(buckets(start, end, grouping)), trend, aligned_previous)
    overview_charts = [charts[index] for index in (0, 1, 2, 5, 6)]
    # Historical broken links are surfaced rather than silently repaired or inferred.
    batches = scoped_bulks(filters, start, end)
    unreconciled = batches.annotate(linked_trays=Count("harvest")).exclude(Trays=F("linked_trays")).count()
    # Count separate R&D snapshots once by seeding date. Commercial counters above
    # are unchanged; templates must keep these figures in an explicitly R&D panel.
    from .research_services import research_materials
    return {"research_materials": research_materials(filters, start, end),
            "cards": metric_cards(definitions, current, previous), "crops": crops,
            "charts": overview_charts, "history_charts": charts, "snapshot": live_snapshot(filters),
            "summary": current, "comparisons": comparisons(definitions, current, previous),
            "previous_start": prev_start, "previous_end": prev_end,
            "unknown_waste_batches": batches.filter(waste_recorded=False).count(),
            "unreconciled_batches": unreconciled}


