# Waste and production analytics

Implemented on local `dev1.0`, based on the existing waste and duplicate-number
fixes. This guide covers Phases 1 and 2. Phase 3 is documented in
[Research & Development](research.md); production predictions and AI API
integrations remain future work.

## Features

- `/waste`: seven KPIs, crop/reason/material charts, historical grouping, previous
  period comparisons, and grouped waste details paginated at 50 rows.
- `/analytics`: Overview, Crop performance and Historical trends tabs. Includes
  all requested crop ratios, crop drill-down charts and a separately identified
  live growing-tray snapshot.
- Both pages require the existing login and reuse shared filters/services. Crop
  choices include inactive crops so their history remains accessible.
- Bulk harvest accepts one optional waste reason and notes. An optional mixed
  reason editor allocates positive whole counts to different reasons. Counts must
  reconcile exactly with the total waste before any database writes occur.
- Existing retry protection, whole-tray calculations, productive-tray output
  allocation and report undo behavior remain in place. Related bulk-harvest links
  open the stored report using `?bulk=ID`, including reports older than the most
  recent ten.

## Maintainer map: what takes input, what it produces, and where it connects

Read this map before changing a metric or a form. The code's nearby docstrings
describe the same contracts at function level; comments identify the important
query boundaries, measurement units and preservation rules.

```mermaid
flowchart TD
    Request[GET /waste or /analytics] --> Routes[farmer/urls.py]
    Routes --> Views[analytics_views.py: authenticated route wrappers]
    Views --> Filters[AnalyticsFilterForm: validate/normalize GET fields]
    Filters --> Services[analytics.py: read-only event aggregation]
    Services --> Records[(Tray / Harvest / BulkHarvest / Plant / Medium)]
    Services --> Context[Python context: cards, charts, rows, comparisons]
    Context --> Templates[waste.html / production.html + shared components]
    Templates --> JSON[analytics_charts.html: safe JSON and DOM hooks]
    JSON --> Charts[analytics.js: SVG, legends, sorting and tabs]
    Styles[_analytics.scss via _all.scss] --> Templates
    Styles --> Charts
```

The write path is separate from the read-only dashboards:

```mermaid
flowchart LR
    Editor[index.html + waste_reason_editor.html] --> Browser[waste_reasons.js: hidden JSON]
    Browser --> Post[POST /harvest]
    Post --> Create[create_bulk_harvest: lock selected trays]
    Create --> Validate[Nbulkharvest.clean: reconciled allocations]
    Validate --> Save[save_bulk_harvest: one atomic write]
    Save --> Batch[(BulkHarvest: stored output + coverage)]
    Save --> Waste[(Wasted Tray: batch link, reason, notes)]
    Save --> Yield[(Harvest: one row per productive Tray)]
```

| Component | Takes | Produces / side effects | Main connection |
| --- | --- | --- | --- |
| `AnalyticsFilterForm` | GET strings | Inclusive date objects, model choices, stable codes; validation errors | `analytics_views.dashboard_response` |
| `waste_dashboard` | Validated filter dict | KPI/chart/detail/comparison context; DB reads only | Waste view/template |
| `production_summary` | Filters, inclusive dates, grouping | `(summary, crop_rows, raw_trend)`; DB reads only | Production dashboard builder |
| `finish_production` | Raw additive production dict | Same dict with weighted ratios and ordered table values | Crop table/overview/trends |
| `production_dashboard` | Validated filter dict | Three-tab context, snapshot and quality notices; DB reads only | Analytics view/template |
| `dashboard_response` | HttpRequest + internal page kind | HTML response, pagination/drill-down query strings | Authenticated URL wrappers |
| `analytics_charts.html` | Chart list + unique group identifier | JSON script and group/index targets | `analytics.js.mountCharts` |
| `analytics.js` | Server chart payload and template DOM | Rendered SVG/tables and local interactions; no data requests | Shared templates and SCSS classes |
| `waste_reasons.js` | Editor controls and any rejected form JSON | Hidden split allocation JSON and browser validity | `Nbulkharvest.clean` |
| `Nbulkharvest.clean` | Parsed POST fields | `waste_allocations`; errors before persistence | `create_bulk_harvest` |
| `save_bulk_harvest` | Valid form + locked ordered trays | Bulk record, per-tray waste metadata and productive Harvest rows | Outer creation transaction |
| `0030` migration | Historical model registry + target DB alias | New metadata/indexes; known positive-waste coverage only | `farmer/models.py` schema |
| `tools/test_analytics.py` | Optional Django test labels | Console results using disposable SQLite | Regression test modules |
| `tools/preview_analytics.py` | Optional local port | Synthetic SQLite, preview CSS and localhost server | Real routes with isolated preview-only login |
| `tools/test_analytics_browser.py` | Running synthetic server | UI assertions and PNGs; synthetic UI submissions | Preview helper, never the production app |

### Shared data contracts

- Filters: `start`, `end` are inclusive dates; `group` is `day`, `week`, `month`
  or `year`; `crop`/`medium` are optional model objects or IDs; `reason` is an
  optional stored waste code. Only validated form values should reach builders.
- Raw production counters: whole tray/pack counts, seed/yield grams, growing-medium
  milliliters and summed duration days/counts. Add these first, derive ratios later.
- Chart payload: `{title, labels, unit, series: [{name, values}], kind?}`. Series
  values align by label index. `None`/JSON null is missing data, not zero.
- Waste allocations: `[{quantity: positive integer, reason: stored code, notes:
  string}]`. The sum must equal `wasted_trays`; never trust browser reconciliation
  as a substitute for server validation.
- Waste detail rows retain original material totals and bulk IDs. Pagination and
  links are view responsibilities; no database lookup belongs inside templates.

### How to extend the code safely

1. For a new metric, define its event date, raw units and denominator first. Add
   additive counters in `blank_production`/`production_summary`, derive ratios in
   `finish_production`, and expose it in cards/charts/tables as needed. Add a
   totals-based regression example rather than averaging averages.
2. `finish_production.performance_values` is ordered to match the last eight
   columns in `production.html`. Keep that list and the headings synchronized.
3. New reason labels/codes start in `Tray.WasteReason`. Existing stored codes are
   historical data: a code change requires a data migration, not just a UI edit.
4. New chart instances need unique `chart_group` values. The group/index pair
   connects JSON, SVG targets and source tables across multiple tabs.
5. Keep date/aggregation rules in Python services. Keep visual layout/colors in
   the SCSS partial, and keep DOM interaction in JavaScript. Current ratio charts
   use null gaps and prior-period alignment; preserve both when changing charts.
6. Use `tools/test_analytics.py` for isolated regressions. The preview/browser
   helpers have explicit synthetic write effects and must never be imported into
   production settings or pointed at the farm database.

## Metric formulas

`farmer/analytics.py` centralizes presentation-neutral calculations for reuse by
views or future read-only endpoints. It does not contact external services.

| Metric | Underlying totals and event date |
| --- | --- |
| Seeded trays | Count trays by Beirut-local seeding date |
| Seeds / medium consumed | Sum each seeded tray's stored inputs by seeding date |
| Harvested trays | Count actual unique Harvest records by harvest date |
| Wasted trays | Count trays by recorded waste date, or their linked batch's harvest date when no separate waste date exists |
| Completed trays | Harvested + wasted trays in the selected dates |
| Waste rate | Wasted / completed × 100 |
| Packs | Sum stored batch pack counts by harvest date |
| Recorded yield | Stored batch packed + mix + loose grams, plus standalone Harvest output; linked per-tray output is not added again |
| Pack / mix yield | Sum the corresponding stored batch weights |
| Packs / harvested tray | Total packs / harvested trays |
| Effective packs / completed tray | Total packs / completed trays |
| Yield / harvested tray | Total recorded yield / harvested trays |
| Effective yield / completed tray | Total recorded yield / completed trays |
| Growing duration | Sum valid elapsed days × tray counts / total valid harvested trays |
| Seeds / seeded tray | Seeding-period input total / seeded trays |
| Medium / seeded tray | Seeding-period input total / seeded trays |
| Yield / seed | Recorded harvest yield / original seed grams of trays harvested during the period |
| Yield / medium | Recorded harvest yield / original liters of medium of trays harvested during the period |
| Average waste / week | Recorded wasted trays × 7 / inclusive selected calendar days |

Ratios always use underlying totals, not averages of batch averages. A zero
denominator is `None` and displays as “—”; a known numerator of zero with a valid
denominator displays zero. Negative growing durations are excluded and flagged.
Seeded, harvested and wasted totals represent event activity, not a seeded-cohort
funnel. Yield/input efficiency deliberately uses harvest-period inputs rather
than unrelated seeding-period consumption.

The existing tray/plant/report templates and allocation code establish seeds in
grams and growing medium in milliliters, despite the historical `medium_weight`
field name. Raw services retain these units. Large card/chart totals use kg/L;
detail tables retain explicit g/mL, and yield/input ratios state g/g or g/L.
No historical unit conversion or crop-setting backfill is performed.

The reference 10-tray case is tested: 8 harvested + 2 wasted, 20 packs, 23 g seed
and 3,000 mL medium per tray produces 20% waste, 2.5 packs/harvested tray, 2 effective
packs/completed tray, 46 g wasted seed and 6,000 mL wasted medium. Productive inputs
are 184 g and 24,000 mL; total seeded inputs are 230 g and 30,000 mL.

## Dates and filters

Analytics and the application timezone use `Asia/Beirut`. Weeks start Saturday and
end Friday. Today, last 7 days, this/last week, this/last month, this/last year and
custom dates are supported. Current periods run through today; previous complete
months/years use their true boundaries. The comparison is the immediately
preceding period with the same inclusive number of calendar days, not necessarily
the prior calendar month/year.

Historical charts group by day, Saturday-start week, month or year, filling empty
buckets. Prior daily events are shifted by the selected period length before
aggregation to align equivalent elapsed dates. Ratio gaps stay null. A weekly
bucket label may precede the selected start; events outside the date range are
still excluded. Date ranges above 100 years or outside representable comparison
boundaries are rejected rather than producing server errors.

Crop and medium filters apply to both pages. The Waste reason filter narrows its
numerator; its rate denominator retains all completed trays for the same crop,
medium and dates. Chart controls expose exact data tables and series toggles.
Waste detail sorting applies within the current page, as stated in the UI.

Live active/upcoming/due/overdue counts ignore historical dates and retain crop
and medium filters. Future seeding is excluded. Upcoming windows include today
and overlap; 7-day counts are also included in 14-day counts. Targets use current
crop duration settings; actual historical growing duration uses recorded dates.

## Data preservation and migration

Apply `python manage.py migrate` before serving the updated app.

`0030_tray_waste_reasons` adds:

- `Tray.waste_reason` with eight stable choices, defaulting to Unknown.
- `Tray.waste_notes`, optional, with entry validation up to 2,000 characters.
- `BulkHarvest.waste_recorded`, internal metadata distinguishing unrecorded waste
  from confirmed zero. Existing positive waste links are marked known; an absent
  historical count remains unknown. New bulk submissions always record coverage,
  including explicit/default zero waste.
- Date indexes on Tray.start, Tray.wasted_on, BulkHarvest.Harvestdate and Harvest.date.

The migration does not rename, renumber or delete original records, change tray
inputs, recalculate output, infer missing waste, or change harvest links. The
previous `0029` duplicate-number migration remains intact. Full-batch undo clears
the released trays' reason metadata and retains the existing active-tray behavior.

Historical batches can have output totals that do not reconcile to actual linked
Harvest rows. The Analytics page flags this and shows stored output and actual
records without creating missing trays or estimating inputs. These data gaps can
affect historical per-tray/input ratios. Similarly, recorded zero waste is not a
claim of confirmed zero loss when historical coverage is missing.

## Architecture and UI

SQL performs filtered event aggregation; no per-tray/crop query loops are used in
analytics. The production payload requires at most 14 queries in its regression
test. Active batch grouping now uses two portable queries and includes medium in
the grouping key so incompatible media are not harvested together. Detailed waste
groups are paginated; chart source tables are built only when opened. Long line
charts use polylines/readouts rather than thousands of focusable SVG points.

No chart library existed in the project. Charts use local JavaScript/SVG with
legends, tooltips/readouts and accessible data tables; no CDN is required. Tabs
support keyboard navigation; filters use native labels and controls. Layouts
contain table/chart scrolling at narrow widths, with no page-level overflow.

All new styling is in `farmer/sass/pages/_analytics.scss`, included by the existing
`_all.scss` partial and reusing the index theme variables. **`style.scss` and
`static/Capstone/style.css` remain unmodified.** Use the project's normal SCSS
compilation process when deploying. Validation compiled the unchanged entry point
to `.test-artifacts/analytics-preview.css` only.

## Verification

Run `python -B tools/test_analytics.py` in the project's Python environment. This
overrides the database with isolated in-memory SQLite and checks migration drift
before running all farmer tests. It never connects to the farm database.

Phase 1 was verified before extending Phase 2: 55 passing checks, two skipped
PostgreSQL-specific concurrency checks. Final suite results are recorded in the
delivery message. Coverage includes reference calculations, mixed/unknown reasons,
integer quantities, fully/partially wasted batches, rollback/replay protection,
undo, historical crop-setting changes, zero denominators, all date presets,
Beirut midnight, weekly/monthly/yearly grouping, weighted averages, pagination,
filter errors, authentication, escaping and bounded query counts.

The supplied backup was restored into an isolated in-memory schema at `0028`,
then migrated through `0030`. Every original business field was compared before
and after: 26 crops, 3 media, 8,852 trays, 1,325 batches and 8,623 harvest records
were preserved. The backup itself and the live database were not modified.

For synthetic browser testing, install the optional development tools
`sass-embedded` and `playwright`, then run `tools/preview_analytics.py` and
`tools/test_analytics_browser.py`. The preview listens on localhost only and uses
its own `.test-artifacts/analytics-preview-PORT.sqlite3` and private preview photo
root. Its automatic synthetic login
exists only inside this helper, never in production settings. Screenshots are
stored under `.test-artifacts`. Browser tests cover 1440px, 390px and 320px layouts,
tabs, series toggles, data tables, sorting, invalid filters and mixed-reason entry.

Final server regression suite: **69 tests: 67 passed, 2 skipped**. Migration drift
and Django system checks passed. The SCSS entry point compiled successfully into
the isolated preview output; browser checks passed at all three viewport sizes,
with no uncaught JavaScript errors or page-level horizontal overflow.

PostgreSQL-specific concurrency checks require a dedicated PostgreSQL test
database and were not run locally. No live migration, deployment, predictions or
AI integration was performed.

## File manifest

Modified existing files:

- `.gitignore`: excludes local development artifacts.
- `Capstone/settings.py`: Beirut timezone.
- `farmer/models.py`: waste metadata and date indexes.
- `farmer/forms.py`: reason allocations and shared analytics filters.
- `farmer/dfunctions/bulkharvest.py`: persist validated reason allocations/coverage.
- `farmer/dfunctions/edititems.py`: undo metadata and efficient compatible batch grouping.
- `farmer/views.py`: direct historical batch report lookup and documentation.
- `farmer/urls.py`: authenticated Waste and Analytics routes.
- `templates/farmer/layout.html`: navigation, page script hooks and valid head markup.
- `farmer/templates/farmer/index.html`: optional split-reason entry.
- `farmer/sass/pages/_all.scss`: include the analytics partial.
- `farmer/test_tray_writes.py`: migrate regression fixtures back to the current schema.

New files:

- `farmer/analytics.py`, `farmer/analytics_views.py`.
- `farmer/migrations/0030_tray_waste_reasons.py`.
- `farmer/templates/farmer/waste.html`, `production.html`.
- `farmer/templates/farmer/analytics_filters.html`, `analytics_cards.html`,
  `analytics_charts.html`, `analytics_comparison.html`, `waste_reason_editor.html`.
- `farmer/sass/pages/_analytics.scss`.
- `static/Capstone/analytics.js`, `static/Capstone/waste_reasons.js`.
- `farmer/test_waste_analytics.py`, `farmer/test_production_analytics.py`.
- `tools/test_analytics.py`, `tools/preview_analytics.py`,
  `tools/test_analytics_browser.py`.
- `docs/analytics.md` (this document).
