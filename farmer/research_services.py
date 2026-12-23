"""R&D write transactions and read-only presentation data, called by research_views.

No function creates a commercial Tray/Harvest. Units are g, mL, °C and explicitly
named journal units. Uploaded originals are decoded then re-encoded without EXIF;
private file paths are never included in public/template observation data.
"""
from collections import defaultdict
from datetime import datetime, time
from decimal import Decimal
from io import BytesIO
import warnings
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Count, Sum, Q
from django.urls import reverse
from PIL import Image, ImageOps, UnidentifiedImageError

from .analytics import BEIRUT
from .models import Experiment, TestingTray, JournalEntry, JournalImage
from .research_forms import ExperimentForm, TestingTrayForm, JournalForm, TrayCompletionForm, ExperimentCompletionForm, ExperimentResultsForm
from .research_storage import ResearchImageStorage

# These caps bound decoding/storage work; content validation does not trust names/MIME.
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_IMAGE_PIXELS = 20_000_000
MAX_IMAGES = 10
MEASUREMENTS = [
    ("temperature_c", "Temperature", "°C"), ("humidity_percent", "Relative humidity", "%"),
    ("water_ph", "Water pH", "pH"), ("water_ec", "Water EC", "mS/cm"),
    ("water_ml", "Water quantity", "mL"), ("germination_percent", "Germination", "%"),
    ("light_hours", "Light duration", "hours"), ("light_intensity", "Light intensity", ""),
    ("applied_weight_kg", "Applied weight", "kg"),
]


class ResearchValidationError(Exception):
    """Carry a bound form back to its view without losing entered values/errors."""
    def __init__(self, form, message=None):
        """Take a form/optional business error; expose form to the HTML error response."""
        if message:
            form.add_error(None, message)
        self.form = form
        super().__init__(message or "Please correct the research form.")


def require_valid(form):
    """Take a bound form; return it if valid or raise with user-facing field errors."""
    if not form.is_valid():
        raise ResearchValidationError(form)
    return form


@transaction.atomic
def save_experiment(data, instance=None):
    """Take POST data/optional experiment; lock edits and return the saved experiment."""
    if instance:
        instance = Experiment.objects.select_for_update().get(pk=instance.pk)
    return require_valid(ExperimentForm(data, instance=instance)).save()


@transaction.atomic
def create_testing_trays(data, user):
    """Validate initial parameters; return new R&D trays and create their Day 0 entries.

    Parent locking serializes creation against experiment completion/crop edits.
    All rows commit together. tray_count describes physical trays, never fractions.
    """
    form = require_valid(TestingTrayForm(data))
    values = form.cleaned_data
    parent = values.get("experiment")
    if parent:
        parent = Experiment.objects.select_for_update().get(pk=parent.pk)
        if parent.status == Experiment.Status.COMPLETED or parent.crop_id != values["crop"].pk or values["seeded_on"] < parent.start_date:
            raise ResearchValidationError(form, "The experiment changed. Reload before adding testing trays.")
    trays = []
    initial = {key: values[key] for key in form.Meta.fields}
    for _ in range(values["tray_count"]):
        tray = TestingTray.objects.create(**initial)
        JournalEntry.objects.create(tray=tray, kind=JournalEntry.Kind.SEEDING, created_by=user,
                                    date_only=True,
                                    observed_at=datetime.combine(tray.seeded_on, time.min, BEIRUT),
                                    notes=tray.initial_notes or "Seeding recorded. Original parameters are stored on this testing tray.")
        trays.append(tray)
    return trays


def optimize_image(upload):
    """Take an uploaded JPEG/PNG/WebP; return sanitized (full_jpeg, thumbnail) bytes.

    Reject >8 MB, >20 MP, corrupt/unsupported content regardless of filename.
    Orientation is applied before EXIF removal. Output has maximum edge 2048/360.
    No files are written here; save_journal handles storage after all validation.
    """
    if upload.size > MAX_IMAGE_BYTES:
        raise ValidationError("Each image must be at most 8 MB.")
    try:
        upload.seek(0)
        raw = upload.read(MAX_IMAGE_BYTES + 1)
        if len(raw) > MAX_IMAGE_BYTES:
            raise ValidationError("Each image must be at most 8 MB.")
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(raw)) as candidate:
                if candidate.format not in {"JPEG", "PNG", "WEBP"} or candidate.width * candidate.height > MAX_IMAGE_PIXELS:
                    raise ValidationError("Use JPEG, PNG or WebP images up to 20 megapixels.")
                candidate.verify()
            with Image.open(BytesIO(raw)) as original:
                image = ImageOps.exif_transpose(original).convert("RGB")
                image.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
                full, thumbnail = BytesIO(), BytesIO()
                image.save(full, format="JPEG", quality=85, optimize=True)
                image.thumbnail((360, 360), Image.Resampling.LANCZOS)
                image.save(thumbnail, format="JPEG", quality=80, optimize=True)
                return full.getvalue(), thumbnail.getvalue()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombWarning, Image.DecompressionBombError):
        raise ValidationError("The file is not a supported, readable image.")


def save_journal(data, files, tray, user, entry=None):
    """Take POST/files and authorized objects; return a saved entry with private images.

    Forms bind tray identity on the server. Database writes are atomic; storage
    writes are explicitly cleaned up if metadata persistence fails. Edits preserve
    the author and existing attachments; removal has its own authenticated action.
    """
    stored = []
    storage = ResearchImageStorage()
    try:
        with transaction.atomic():
            locked_tray = TestingTray.objects.select_for_update().get(pk=tray.pk)
            if entry:
                entry = JournalEntry.objects.select_for_update().get(pk=entry.pk, tray=locked_tray)
            form = require_valid(JournalForm(data, files, tray=locked_tray, instance=entry))
            uploads = list(form.cleaned_data.get("images") or [])
            if form.cleaned_data.get("camera_image"):
                uploads.append(form.cleaned_data["camera_image"])
            existing = entry.images.count() if entry else 0
            if existing + len(uploads) > MAX_IMAGES:
                raise ResearchValidationError(form, "Each entry can hold at most 10 images. Remove an attachment first.")
            try:
                optimized = [optimize_image(upload) for upload in uploads]
            except ValidationError as error:
                raise ResearchValidationError(form, error.messages[0])
            saved = form.save(commit=False)
            # A manually submitted timestamp has explicit time precision; generated
            # date-only events are distinguishable until a user deliberately edits one.
            saved.date_only = False
            if not saved.pk:
                saved.created_by = user
            saved.save()
            for full, thumbnail in optimized:
                identifier = uuid4().hex
                full_name = storage.save(f"journal/{identifier}.jpg", ContentFile(full))
                stored.append(full_name)
                thumb_name = storage.save(f"journal/{identifier}-thumb.jpg", ContentFile(thumbnail))
                stored.append(thumb_name)
                JournalImage.objects.create(entry=saved, image=full_name, thumbnail=thumb_name,
                                             description=form.cleaned_data.get("image_description", ""))
            return saved
    except Exception:
        # File storage is outside SQL rollback. Remove only files created by this call.
        for name in stored:
            storage.delete(name)
        raise


@transaction.atomic
def complete_tray(data, tray, user):
    """Record one terminal result and a dated journal event; reject repeated completion."""
    locked = TestingTray.objects.select_for_update().get(pk=tray.pk)
    if locked.experiment_id:
        Experiment.objects.select_for_update().get(pk=locked.experiment_id)
    form = TrayCompletionForm(data, instance=locked)
    if locked.status != TestingTray.Status.GROWING:
        form.is_valid()
        raise ResearchValidationError(form, "This tray already has a recorded outcome; it cannot be completed twice.")
    require_valid(form)
    saved = form.save()
    JournalEntry.objects.create(tray=saved, created_by=user,
                                date_only=True,
                                observed_at=datetime.combine(saved.completed_on, time.min, BEIRUT),
                                kind=JournalEntry.Kind.HARVEST if saved.status == TestingTray.Status.HARVESTED else JournalEntry.Kind.PROBLEM,
                                notes=f"Outcome recorded: {saved.get_status_display()}. " + saved.final_observations)
    return saved


@transaction.atomic
def complete_experiment(data, experiment):
    """Lock a parent and record a human conclusion only after its trays are complete."""
    locked = Experiment.objects.select_for_update().get(pk=experiment.pk)
    form = ExperimentCompletionForm(data, instance=locked)
    if locked.status == Experiment.Status.COMPLETED:
        form.is_valid()
        raise ResearchValidationError(form, "This experiment is already completed and retained for reference.")
    require_valid(form)
    saved = form.save(commit=False)
    saved.status = Experiment.Status.COMPLETED
    saved.save()
    return saved


@transaction.atomic
def save_experiment_results(data, experiment):
    """Take reviewed conclusions; update only result fields on a completed experiment.

    The original start/crop/completion date and tray methods stay fixed. Called by
    the dedicated results route so users can record later findings without
    reopening the experiment or duplicating any tray/material/outcome records.
    """
    locked = Experiment.objects.select_for_update().get(pk=experiment.pk)
    form = ExperimentResultsForm(data, instance=locked)
    if locked.status != Experiment.Status.COMPLETED:
        form.is_valid()
        raise ResearchValidationError(form, "Complete the experiment before reviewing its results.")
    return require_valid(form).save()


def research_materials(filters, start=None, end=None):
    """Return R&D-only seeding input totals/unknown counts; never alter commercial KPIs.

    Accept optional crop/medium and inclusive seeding-date bounds. Called by the
    R&D dashboard and a separately labeled commercial Analytics material panel.
    Null measurements are counted as unknown, not silently claimed as zero use.
    """
    query = TestingTray.objects.all()
    for key in ("crop", "medium"):
        if filters.get(key):
            query = query.filter(**{key: filters[key]})
    if start:
        query = query.filter(seeded_on__gte=start)
    if end:
        query = query.filter(seeded_on__lte=end)
    return material_totals(query)


def material_totals(query):
    """Take a scoped TestingTray QuerySet; return exact g/mL totals and missing counts."""
    totals = query.aggregate(trays=Count("pk"), seeds=Sum("seed_grams"), medium=Sum("medium_ml"),
                             known_seeds=Count("seed_grams"), known_medium=Count("medium_ml"))
    totals["unknown_seeds"] = totals["trays"] - totals.pop("known_seeds")
    totals["unknown_medium"] = totals["trays"] - totals.pop("known_medium")
    if not totals["trays"]:
        totals["seeds"] = totals["medium"] = Decimal(0)
    return totals


def dashboard_context(filters):
    """Return scoped R&D KPIs/querysets/recent entries for paginated view rendering."""
    experiments = Experiment.objects.select_related("crop")
    trays = TestingTray.objects.select_related("crop", "medium", "experiment")
    for key, value in filters.items():
        if not value:
            continue
        if key == "crop":
            experiments, trays = experiments.filter(crop=value), trays.filter(crop=value)
        elif key == "status":
            experiments, trays = experiments.filter(status=value), trays.filter(experiment__status=value)
        elif key == "objective":
            experiments, trays = experiments.filter(objective__icontains=value), trays.filter(experiment__objective__icontains=value)
        elif key in {"start", "end"}:
            lookup = "gte" if key == "start" else "lte"
            experiments = experiments.filter(**{f"start_date__{lookup}": value})
            trays = trays.filter(**{f"seeded_on__{lookup}": value})
    counts = experiments.aggregate(total=Count("pk"), active=Count("pk", filter=Q(status="active")),
                                   completed=Count("pk", filter=Q(status="completed")),
                                   successful=Count("pk", filter=Q(status="completed", outcome="successful")),
                                   unsuccessful=Count("pk", filter=Q(status="completed", outcome="unsuccessful")),
                                   inconclusive=Count("pk", filter=Q(status="completed", outcome="inconclusive")))
    return {"experiments": experiments.order_by("-start_date", "-pk"), "testing_trays": trays.order_by("-seeded_on", "-pk"),
            "counts": counts, "active_trays": trays.filter(status=TestingTray.Status.GROWING).count(),
            "materials": material_totals(trays),
            "recent_entries": JournalEntry.objects.filter(tray__in=trays).select_related("tray__crop").order_by("-observed_at", "-pk")[:10]}


def measurement_rows(entry):
    """Return recorded label/value/unit triples for a timeline; missing values stay absent."""
    rows = [{"label": label, "value": getattr(entry, key), "unit": entry.light_unit if key == "light_intensity" else unit}
            for key, label, unit in MEASUREMENTS if getattr(entry, key) is not None]
    for key, label in [("water_source", "Water source"), ("covering_method", "Covering method"), ("plant_health", "Plant health")]:
        if getattr(entry, key):
            rows.append({"label": label, "value": getattr(entry, key), "unit": ""})
    for key, label in [("visible_mold", "Visible mold"), ("pests_present", "Pests present")]:
        value = getattr(entry, key)
        if value is not None:
            rows.append({"label": label, "value": "Yes" if value else "No", "unit": ""})
    return rows


def comparison_context(trays):
    """Take prefetched experiment trays; return side-by-side rows and measured charts.

    A chart uses the last recorded value per metric/growing day, never a guessed
    missing value or inferred conclusion. All intraday readings remain in journals.
    """
    trays = list(trays)
    rows = []
    definitions = [("Role", lambda t: "Control" if t.is_control else "Test"),
                   ("Seed supplier / lot", lambda t: " / ".join(filter(None, [t.seed_supplier, t.seed_lot])) or None),
                   ("Seeds (g)", lambda t: t.seed_grams), ("Medium", lambda t: t.medium.name if t.medium else None),
                   ("Medium quantity (mL)", lambda t: t.medium_ml), ("Soaking (hours)", lambda t: t.soaking_hours),
                   ("Initial covering", lambda t: t.covering_method or None), ("Initial pressure/stacking", lambda t: t.pressure_conditions or None),
                   ("Final germination (%)", lambda t: t.final_germination),
                   ("Last measured germination (%)", lambda t: latest_recorded(t, "germination_percent")),
                   ("Last recorded visible mold", lambda t: latest_recorded(t, "visible_mold")),
                   ("Last recorded pest presence", lambda t: latest_recorded(t, "pests_present")),
                   ("Growing days (to completion or today)", lambda t: t.growing_days),
                   ("Harvest weight (g)", lambda t: t.harvest_grams), ("Final quality", lambda t: t.final_quality or None),
                   ("Outcome", lambda t: t.get_status_display()), ("Waste reason", lambda t: t.waste_reason_label if t.waste_reason else None)]
    for label, getter in definitions:
        rows.append({"label": label, "values": [getter(tray) for tray in trays]})
    environmental = []
    day_values = defaultdict(dict)
    for tray in trays:
        history = []
        for entry in tray.entries.all():
            measures = measurement_rows(entry)
            if measures:
                history.append({"day": entry.growing_day, "date": entry.observed_at, "measurements": measures})
            for key, label, unit in MEASUREMENTS:
                value = getattr(entry, key)
                if value is not None:
                    unit = entry.light_unit if key == "light_intensity" else unit
                    day_values[(key, label, unit)].setdefault(tray.pk, {})[entry.growing_day] = float(value)
        environmental.append({"tray": tray, "history": history})
    charts = []
    for (key, label, unit), series in day_values.items():
        if not any(len(values) >= 2 for values in series.values()):
            continue
        measured_days = {day for values in series.values() for day in values}
        days = list(range(min(measured_days), max(measured_days) + 1))
        charts.append({"title": f"{label} by growing day", "kind": "line", "unit": unit,
                       "labels": [f"Day {day}" for day in days],
                       "series": [{"name": tray.identifier, "values": [series.get(tray.pk, {}).get(day) for day in days]} for tray in trays]})
    return {"trays": trays, "comparison_rows": rows, "environmental": environmental, "charts": charts}


def latest_recorded(tray, field):
    """Return the latest non-null prefetched measurement, or unknown; no inference."""
    for entry in reversed(list(tray.entries.all())):
        value = getattr(entry, field)
        if value is not None:
            return "Yes" if value is True else "No" if value is False else value
    return None


def observation_context(entry):
    """Return structured context for a future authorized consumer, not a public API.

    Caller must enforce authentication. Returns IDs, recorded parameters, dates,
    measurements, notes and authenticated image URLs; no filesystem paths or AI
    recommendations are produced. Shared identity links preserve original context.
    """
    tray = entry.tray
    return {"entry_id": entry.pk, "tray_id": tray.pk, "identifier": tray.identifier,
            "experiment_id": tray.experiment_id, "crop_id": tray.crop_id,
            "seeded_on": tray.seeded_on.isoformat(), "observed_at": entry.observed_at.isoformat(),
            "growing_day": entry.growing_day, "date_only": entry.date_only, "kind": entry.kind, "notes": entry.notes,
            "initial_parameters": {"seed_supplier": tray.seed_supplier, "seed_lot": tray.seed_lot,
                "seed_grams": tray.seed_grams, "medium_id": tray.medium_id, "medium_ml": tray.medium_ml,
                "soaking_hours": tray.soaking_hours, "covering_method": tray.covering_method,
                "pressure_conditions": tray.pressure_conditions, "is_control": tray.is_control},
            "outcome": {"status": tray.status, "completed_on": tray.completed_on,
                "harvest_grams": tray.harvest_grams, "final_germination": tray.final_germination,
                "quality": tray.final_quality, "waste_reason": tray.waste_reason},
            "measurements": measurement_rows(entry),
            "images": [{"id": image.pk, "description": image.description,
                        "url": reverse("research-image", args=[image.pk])} for image in entry.images.all()]}
