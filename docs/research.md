# Phase 3 — Research & Development

This update adds R&D on local `dev1.0`, retaining the committed Phase 1/2 work.
It does not implement AI recommendations, external APIs or production planning.

## Features and workflow

- **R&D dashboard:** active experiments/testing trays, completed/successful/
  unsuccessful/inconclusive counts, recent observations, start dates and growing
  days. Filter by crop, parent status, date bounds and objective text.
- **Experiments:** research objective, problem, expected outcome, notes and status.
  Add one or many trays; repeat creation with other parameters to compare methods.
- **Standalone trays:** choose no experiment. Each tray receives an automatic,
  stable `RD-000001` style identifier and an optional human label.
- **Initial parameters:** crop, control/test role, supplier/lot, actual seed grams,
  medium/mL, seeding date, soaking, covering, pressure/stacking and notes. Most
  fields are optional. Only crop, actual seeding date and whole tray count are
  required. No quantity is inferred from a crop default.
- **Journal:** quick note, timestamp and entry type remain visible; measurements
  and photos are optional collapsed sections. Entries can be edited/deleted and
  multiple readings per day are retained in chronological timestamp/ID order.
- **Photos:** multiple desktop/mobile uploads, camera input where supported,
  authenticated thumbnails/full views, per-image descriptions and removal.
- **Outcomes:** record harvested/wasted status, completion date, measured yield,
  germination, quality, waste reason and final notes. A tray cannot be completed
  twice. The service adds the outcome to its timeline.
- **Results:** complete an experiment after its growing trays finish; record a
  human conclusion, successful/unsuccessful/inconclusive outcome, recommended
  method and whether another experiment is needed. Later conclusions can be
  reviewed without changing initial parameters or completion dates.
- **Comparison:** side-by-side methods/outcomes and environmental histories, ten
  trays per page, with measured growing-day charts and explicit unknown values.

## Data flow and code ownership

```mermaid
flowchart TD
    URL[farmer/urls.py: research routes] --> View[research_views.py: login and HTTP adapter]
    View --> Form[research_forms.py: typed validation]
    Form --> Service[research_services.py: transactions and read models]
    Service --> Models[research_models.py: Experiment / TestingTray / JournalEntry]
    Models --> Catalogs[Shared Plant and Medium catalogs]
    Service --> ImageModel[JournalImage metadata]
    ImageModel --> Private[research_storage.py: private optimized files]
    View --> Templates[templates/farmer/research components]
    Templates --> Chart[Existing analytics.js charts / sorting]
    Styling[_research.scss through _all.scss] --> Templates
    Service --> MaterialPanel[Separate R&D material panel in production analytics]
```

| Component | Takes | Produces / connects to |
| --- | --- | --- |
| `research_models.py` | Validated field values | Separate R&D tables; imported at the bottom of `models.py` for discovery |
| `ExperimentForm` / `TestingTrayForm` | Submitted initial fields | Validated snapshots and parent/crop/date consistency |
| `JournalForm` | Entry POST/files plus server-selected tray | Optional typed measurements and image uploads; errors before persistence |
| `create_testing_trays` | POST data and authenticated user | Whole TestingTray records and date-only Day 0 journal entries, atomically |
| `save_journal` | POST/files, authorized tray/user, optional entry | Saved observation and private images; cleans files if its SQL write fails |
| `optimize_image` | Uploaded file | Sanitized JPEG/full and thumbnail bytes; no filesystem writes |
| `complete_tray` | Valid terminal result, tray and user | One R&D outcome and date-only timeline event; no commercial Harvest |
| `complete_experiment` | Result fields and parent | Completed experiment after all linked trays finish |
| `save_experiment_results` | Later human result review | Updated conclusions/outcome; dates and initial experiment identity stay fixed |
| `research_materials` | Crop/medium and inclusive seeding dates | R&D-only g/mL totals and unmeasured-input counts |
| `dashboard_context` | Validated R&D filters | Counts, scoped list querysets and recent observations |
| `comparison_context` | Up to ten trays with observations prefetched | Table rows, recorded conditions and existing chart-format dictionaries |
| `observation_context` | An authorized JournalEntry | Structured identifiers, initial inputs, results, measurements and authorized image URLs; no public API |
| `research_views.py` | Authenticated HttpRequest/route IDs | Validated service calls, paginated HTML or authorized JPEG responses |
| `ResearchImageStorage` | Configured private root | Files outside public MEDIA_ROOT; `.url()` deliberately raises |

Every non-trivial new Python helper/method has a docstring covering its purpose,
inputs/outputs or side effects. Shared templates document required context and
their service/JavaScript connections. SCSS comments identify component groups.
The existing JavaScript filter helper has a documented guard for R&D's explicit
date inputs, which do not use analytics preset controls.

## Historical and calculation rules

- `TestingTray` is a distinct database model, not a commercial `Tray` flag. No R&D
  service creates `Harvest` or `BulkHarvest`. Commercial analytics remain unchanged
  by default, including when experimental trays are harvested or wasted.
- Research material use is counted once per TestingTray on its seeding date.
  Quantities use decimal grams/milliliters; the number of physical trays is always
  an integer. A group-creation POST can create 1–100 individual records.
- Missing input quantities remain NULL. Reports show measured subtotals with
  missing counts, rather than claiming unknown consumption is zero. An empty tray
  scope has known zero use. Unknown differs from a deliberately measured zero.
- A separate R&D consumption panel appears on the commercial Analytics Overview,
  using the same crop/medium/date filters. It is not added to commercial KPI totals.
- Day 0 is the seeding date. Growing day uses the observation's **Asia/Beirut**
  calendar date minus that date, rather than rounding elapsed hours. Completion
  duration uses actual recorded dates, not the crop's configured growing duration.
- Automatic seeding/outcome events have only a date; midnight is an internal
  ordering placeholder. `JournalEntry.date_only` makes the UI/export distinguish
  these from measured clock times. A deliberate manual timestamp edit changes
  that entry to timestamp precision.
- Initial tray parameters have no edit route. Later growing-method/condition
  changes belong in timestamped journal entries. Editing/deleting an observation
  is an explicit user correction; no automatic condition carry-forward occurs.
- Experiment crop/start cannot change after trays exist. Completed initial
  parameters remain retained. Result review is separate from initial editing.
- Charts use the last measured value **per metric, tray and growing day**. Every
  intraday observation is retained in the journal/environmental history. At least
  two measured days for a tray/metric are required to draw a changes chart.
  Missing growing days are NULL gaps; measurements are never invented or averaged
  into a scientific conclusion. Light measurements retain lux/PPFD units separately.
- Date filters use experiment starts and tray seeding independently. Parent status/
  objective filters omit standalone trays; leaving them blank includes standalone
  work. All scoped cards, material sums, recent observations and lists agree.

## Photo validation, privacy and lifecycle

- Accepted content: JPEG, PNG, WebP, detected by decoding rather than trusting
  filenames or browser MIME values. SVG/GIF/HEIC and unreadable content are rejected.
- Limits: 8 MB / 20 megapixels per upload and at most ten images on an entry,
  including its existing files and a new camera upload.
- Images are orientation-corrected, stripped of EXIF and encoded as JPEG (quality
  85) up to a 2,048-pixel long edge. Thumbnails use 360 pixels/quality 80. “Full
  view” means this optimized full image, not retention of the raw uploaded original.
- Random server filenames prevent using submitted names as storage paths. Images
  live in `RESEARCH_IMAGE_ROOT`, default `private_research_media/`, outside
  `MEDIA_ROOT`; do not configure a public static/media alias for this directory.
- Only login-protected image-ID routes serve bytes, with `private, no-store` and
  `nosniff` headers. The farm's existing shared authenticated-user permissions are
  reused; this phase does not introduce per-user tenancy or private experiments.
- New-file writes are explicitly cleaned up if their metadata write fails. File
  deletion on individual removal/journal cascade is scheduled after SQL commits;
  rollback does not remove referenced files. Back up the private root together
  with the database, and grant the app process write access to it.
- All mutations use CSRF-protected POSTs. GET deletion URLs show confirmation only.
  Uploaded files must be selected again after validation errors, as browser file
  controls cannot safely be repopulated by the server.
- Future authorized consumers can call `observation_context()` and follow its
  authenticated image URLs. No external AI request, recommendation or public API
  endpoint is included.

## Migration and deployment

1. Install the updated `requirements.txt` (adds `Pillow==12.1.0`; its existing
   UTF-16 file encoding is retained).
2. Run `python manage.py migrate`. New migration
   `0031_research_and_journals` creates only R&D tables and their foreign keys/indexes.
   Existing commercial IDs, quantities, links and output records are not rewritten.
3. Run the project's normal SCSS build during deployment. `_research.scss` is
   forwarded by the existing `pages/_all.scss` compilation structure, reusing
   index theme variables and shared analytics components.
4. Provision/back up the private image directory; keep it off public media routes.
   Configure the deployment upload-body limit to accommodate intended photo batches.

**`style.scss` and `static/Capstone/style.css` remain unmodified in this update.**
Validation compiled the unchanged SCSS entry point to an ignored preview artifact.
The branch was fast-forwarded to retain the already committed analytics work;
generated Python caches encountered during the switch were backed up separately.

## Testing

`python -B tools/test_analytics.py` runs all farmer regressions in disposable SQLite,
checking Django system configuration and migration drift first. New
`farmer/test_research.py` checks minimal/multiple tray creation, parent consistency,
snapshots, journals/edits/Day 0, unknown values, private optimized uploads, invalid
size/count/content, storage rollback, attachment removal/cascades, result completion/
review, material accuracy, commercial isolation, authentication/CSRF and query bounds.

For UI checks, start `python -B tools/preview_analytics.py 8767`, then run
`python -B tools/test_research_browser.py`. The helper uses an isolated per-port
SQLite database and private photo root under `.test-artifacts`, never the live
database or normal attachment root. Restart the preview after code/URL changes.
It creates synthetic records through the real forms and captures dashboard,
journal, comparison and quick-note screens at 1440, 390 and 320 pixels.

Latest verified server run: **85 tests, 83 passed and two PostgreSQL-only
concurrency tests skipped**. Browser creation/photo/outcome workflows and all twelve
page/viewport combinations passed, without uncaught JavaScript errors or page-level
horizontal overflow. SCSS compilation and migration-drift checks passed.

The supplied backup was restored into an isolated in-memory pre-constraint schema,
then brought through the existing migrations and `0031`. Phase 3 preserved every
original commercial field and legacy-number flag across 26 crops, 3 media,
8,852 trays, 1,325 bulk harvests and 8,623 harvest records. The source backup and
live database were not modified. The existing Waste/Analytics browser regression
suite also passed its six desktop/mobile page combinations against the fresh preview.

PostgreSQL concurrency behavior and physical mobile-camera capture were not tested
on actual hardware. Native camera support depends on the browser/device; ordinary
multi-image upload remains available. Comparisons paginate ten trays, and chart
source tables use the shared lazy renderer. No live migration/deployment was run.

## File manifest and maintenance

New:

- `farmer/research_models.py`: records/units/identity, date-only precision and file cleanup signal.
- `farmer/research_forms.py`: typed input, optional fields and state/measurement validation.
- `farmer/research_services.py`: transactional writes, read models, comparisons and future context export.
- `farmer/research_storage.py`: dynamically configured private filesystem storage.
- `farmer/research_views.py`: authenticated HTTP adapters and private image serving.
- `farmer/migrations/0031_research_and_journals.py`: additive schema.
- `farmer/templates/farmer/research/`: base, field, form, materials, tray table,
  dashboard, experiment, tray journal, comparison and removal confirmation components.
- `farmer/sass/pages/_research.scss`: R&D-only styling.
- `farmer/test_research.py`, `tools/test_research_browser.py`: server/UI regressions.
- `docs/research.md`: this maintenance/delivery guide.

Updated:

- `farmer/models.py`: discover R&D models without changing commercial queries.
- `farmer/urls.py`, `templates/farmer/layout.html`: R&D navigation/routes and root-safe catalog/report links.
- `farmer/analytics.py`, `farmer/templates/farmer/production.html`: separate R&D material panel.
- `static/Capstone/analytics.js`: reuse filters without assuming a preset field exists.
- `farmer/sass/pages/_all.scss`: forward the new partial.
- `Capstone/settings.py`, `.gitignore`, `requirements.txt`: private root and image dependency.
- `farmer/test_tray_writes.py`: restore migration fixtures to the latest schema.
- `tools/preview_analytics.py`: isolate both preview SQL and private files per port.
- `tools/test_analytics_browser.py`: optional port argument for commercial UI regressions against the current preview.
- `README.md`, `docs/analytics.md`: connect the Phase 3 guide and current preview conventions.

To add a measurement, update `JournalEntry`, create a migration, expose it in
`JournalForm.Meta.fields` with units/validators, and add its display/chart definition
to `MEASUREMENTS` in the service. Add tests for known zero, unknown and range errors.
To add a chart, preserve the existing `{title, labels, unit, series, kind}` contract
and give the included chart component a unique group ID. Keep calculations out of
templates and all layout/colors in the relevant SCSS partial.
