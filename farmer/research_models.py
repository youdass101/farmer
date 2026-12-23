"""R&D tables discovered through models.py; catalogs are shared, production is not.

TestingTray never creates a commercial Tray/Harvest, preventing duplicate material
or outcome counting. Initial g/mL values are snapshots; changes go in the journal.
"""
from django.conf import settings
from django.core.validators import MinValueValidator, MaxValueValidator
from django.db import models, transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.utils import timezone
from .research_storage import ResearchImageStorage


class Experiment(models.Model):
    """A research question, its testing trays and human-authored final conclusion."""
    class Status(models.TextChoices):
        PLANNED = "planned", "Planned"
        ACTIVE = "active", "Active"
        PAUSED = "paused", "Paused"
        COMPLETED = "completed", "Completed"

    class Outcome(models.TextChoices):
        SUCCESSFUL = "successful", "Successful"
        UNSUCCESSFUL = "unsuccessful", "Unsuccessful"
        INCONCLUSIVE = "inconclusive", "Inconclusive"

    name = models.CharField(max_length=200)
    crop = models.ForeignKey("farmer.Plant", on_delete=models.PROTECT)
    objective = models.CharField(max_length=255, blank=True)
    problem = models.TextField(blank=True)
    expected_outcome = models.TextField(blank=True)
    start_date = models.DateField(default=timezone.localdate, db_index=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.ACTIVE, db_index=True)
    notes = models.TextField(blank=True)
    conclusion = models.TextField(blank=True)
    outcome = models.CharField(max_length=16, choices=Outcome.choices, blank=True)
    recommended_method = models.TextField(blank=True)
    another_experiment = models.BooleanField(null=True, blank=True)
    completed_on = models.DateField(null=True, blank=True)

    @property
    def growing_days(self):
        """Return elapsed days to completion/today for research dashboard display."""
        return ((self.completed_on or timezone.localdate()) - self.start_date).days

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        """Return the authenticated detail route used by forms/back links."""
        from django.urls import reverse
        return reverse("research-experiment", args=[self.pk])


class TestingTray(models.Model):
    """An R&D tray with optional initial parameters and a single recorded outcome.

    Null quantities mean unmeasured; zero means measured zero. Initial methods
    are retained permanently; later changes are timestamped JournalEntry records.
    """
    class Status(models.TextChoices):
        GROWING = "growing", "Growing"
        HARVESTED = "harvested", "Harvested"
        WASTED = "wasted", "Wasted"

    experiment = models.ForeignKey(Experiment, null=True, blank=True, related_name="trays", on_delete=models.PROTECT)
    label = models.CharField(max_length=120, blank=True)
    is_control = models.BooleanField(default=False)
    crop = models.ForeignKey("farmer.Plant", on_delete=models.PROTECT)
    seed_supplier = models.CharField(max_length=200, blank=True)
    seed_lot = models.CharField(max_length=120, blank=True)
    seed_grams = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True, validators=[MinValueValidator(0)])
    medium = models.ForeignKey("farmer.Medium", null=True, blank=True, on_delete=models.PROTECT)
    medium_ml = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    seeded_on = models.DateField(default=timezone.localdate, db_index=True)
    soaking_hours = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    covering_method = models.CharField(max_length=255, blank=True)
    pressure_conditions = models.CharField(max_length=255, blank=True)
    initial_notes = models.TextField(blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.GROWING, db_index=True)
    completed_on = models.DateField(null=True, blank=True)
    harvest_grams = models.DecimalField(max_digits=12, decimal_places=3, null=True, blank=True, validators=[MinValueValidator(0)])
    final_germination = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0), MaxValueValidator(100)])
    final_quality = models.CharField(max_length=255, blank=True)
    waste_reason = models.CharField(max_length=20, blank=True)
    final_observations = models.TextField(blank=True)

    @property
    def identifier(self):
        """Return a stable RD-prefixed key, distinguishable from commercial IDs."""
        return f"RD-{self.pk:06d}" if self.pk else "New R&D tray"

    @property
    def growing_days(self):
        """Return elapsed days from actual seeding to completion/today."""
        return ((self.completed_on or timezone.localdate()) - self.seeded_on).days

    @property
    def waste_reason_label(self):
        """Render the stored code using commercial Tray's shared reason vocabulary."""
        from .models import Tray
        return dict(Tray.WasteReason.choices).get(self.waste_reason, "Not applicable")

    def __str__(self):
        return self.identifier + (f" · {self.label}" if self.label else "")

    def get_absolute_url(self):
        """Return the authenticated tray/journal route for this stable R&D record."""
        from django.urls import reverse
        return reverse("research-tray", args=[self.pk])


class JournalEntry(models.Model):
    """One timestamped observation plus optional measurements for a single tray."""
    class Kind(models.TextChoices):
        SEEDING = "seeding", "Seeding"
        GERMINATION = "germination", "Germination"
        WATERING = "watering", "Watering"
        ENVIRONMENT = "environment", "Environmental change"
        COVERING = "covering", "Covering or stacking change"
        LIGHTING = "lighting", "Lighting change"
        PROBLEM = "problem", "Problem detected"
        TREATMENT = "treatment", "Treatment or intervention"
        OBSERVATION = "observation", "General observation"
        HARVEST = "harvest", "Harvest"
        OTHER = "other", "Other"

    tray = models.ForeignKey(TestingTray, on_delete=models.CASCADE, related_name="entries")
    observed_at = models.DateTimeField(default=timezone.now, db_index=True)
    # Automatic seeding/completion events have a date but no measured clock time.
    # Midnight is only an ordering placeholder; views/exports preserve that precision.
    date_only = models.BooleanField(default=False, editable=False)
    kind = models.CharField(max_length=16, choices=Kind.choices, default=Kind.OBSERVATION)
    notes = models.TextField(blank=True)
    temperature_c = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(-50), MaxValueValidator(100)])
    humidity_percent = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0), MaxValueValidator(100)])
    water_source = models.CharField(max_length=255, blank=True)
    water_ph = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0), MaxValueValidator(14)])
    water_ec = models.DecimalField(max_digits=8, decimal_places=3, null=True, blank=True, validators=[MinValueValidator(0)])
    water_ml = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    germination_percent = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0), MaxValueValidator(100)])
    light_hours = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0), MaxValueValidator(24)])
    light_intensity = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    light_unit = models.CharField(max_length=12, choices=[("lux", "lux"), ("ppfd", "µmol/m²/s")], blank=True)
    covering_method = models.CharField(max_length=255, blank=True)
    applied_weight_kg = models.DecimalField(max_digits=9, decimal_places=3, null=True, blank=True, validators=[MinValueValidator(0)])
    visible_mold = models.BooleanField(null=True, blank=True)
    pests_present = models.BooleanField(null=True, blank=True)
    plant_health = models.TextField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)

    class Meta:
        ordering = ["observed_at", "pk"]

    @property
    def growing_day(self):
        """Return Beirut-local observation date minus seeding date; seeding is Day 0."""
        from .analytics import local_date
        return (local_date(self.observed_at) - self.tray.seeded_on).days


class JournalImage(models.Model):
    """Private image/thumbnail tied to the observation, tray and growing day.

    Use authenticated research-image URLs. storage.url() is deliberately disabled.
    Future authorized consumers can follow entry/tray links to obtain context.
    """
    entry = models.ForeignKey(JournalEntry, on_delete=models.CASCADE, related_name="images")
    image = models.FileField(storage=ResearchImageStorage())
    thumbnail = models.FileField(storage=ResearchImageStorage())
    description = models.CharField(max_length=300, blank=True)


@receiver(post_delete, sender=JournalImage)
def remove_research_image_files(sender, instance, using, **kwargs):
    """Remove private files after metadata deletion commits, including cascades.

    Signal inputs come from Django; a rollback keeps files intact. Each callback
    captures its own storage/name and never uses a request-supplied file path.
    """
    for field in (instance.image, instance.thumbnail):
        if field.name:
            transaction.on_commit(lambda storage=field.storage, name=field.name: storage.delete(name), using=using)
