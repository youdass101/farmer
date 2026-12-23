from django.db import models, router, transaction
from django.contrib.auth.models import AbstractUser
from datetime import datetime, timedelta
from django.conf import settings


class User(AbstractUser):
    pass

    def __str__(self):
        return f"Username: {self.username}"


class TrayCreationRequest(models.Model):
    """Persist successful submission IDs so browser retries cannot create trays twice."""

    id = models.UUIDField(primary_key=True, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    payload_hash = models.CharField(max_length=64)

class Plant(models.Model):
    name = models.CharField(max_length=255, unique=True)
    seeds = models.IntegerField()
    pressure = models.IntegerField()
    blackout = models.IntegerField()
    harvest = models.IntegerField()
    medium_weight = models.IntegerField()
    packweight = models.IntegerField()
    active = models.BooleanField(default=True)
    last_tray_number = models.PositiveBigIntegerField(default=0, editable=False)

    def save(self, *args, **kwargs):
        """Save Plant fields while protecting the persistent tray-number counter.

        Accepts Django Model.save arguments; returns None. Existing-instance
        writes exclude last_tray_number so stale forms cannot rewind numbers.
        Tray.save alone advances that counter under a product row lock.
        """
        if not self._state.adding:
            # Product forms and stale instances must never rewind the allocator.
            fields = kwargs.get("update_fields")
            if fields is None:
                fields = {
                    field.name for field in self._meta.concrete_fields
                    if not field.primary_key and field.attname not in self.get_deferred_fields()
                }
            kwargs["update_fields"] = set(fields) - {"last_tray_number"}
        super().save(*args, **kwargs)

    def clean(self):
        self.name = self.name.capitalize()
        return super().clean()
    
    def __str__(self):
        return f"{self.name} "

class Medium(models.Model):
    name = models.CharField(max_length=255, unique=True)
    soil = models.IntegerField()
    coco = models.IntegerField()

    def clean(self):
        self.name = self.name.capitalize()
        return super().clean()

    def __str__(self):
        return f"{self.name}"
    

class Tray(models.Model):
    class WasteReason(models.TextChoices):
        """Stable stored codes shared by entry forms, filters and analytics labels.

        Renaming display labels is safe; changing codes requires a data migration.
        Unknown is missing reason information, not an assertion of zero waste.
        """
        MOLD = "mold", "Mold or fungal contamination"
        GERMINATION = "germination", "Poor germination"
        GROWTH = "growth", "Poor growing performance"
        QUALITY = "quality", "Poor harvest quality"
        OVERPRODUCTION = "overproduction", "Overproduction"
        PEST = "pest", "Pest damage"
        OTHER = "other", "Other"
        UNKNOWN = "unknown", "Unknown"

    name = models.ForeignKey(Plant, on_delete=models.PROTECT)
    number = models.IntegerField()
    legacy_number = models.BooleanField(default=False, editable=False)
    medium = models.ForeignKey(Medium, on_delete=models.PROTECT)
    start = models.DateTimeField()
    medium_weight = models.IntegerField()
    seeds_weight = models.IntegerField()
    fname = models.CharField(max_length=255)
    wasted_in = models.ForeignKey(
        "BulkHarvest", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="wasted_trays", editable=False,
    )
    wasted_on = models.DateField(null=True, blank=True)
    # Nbulkharvest validates the allocation; save_bulk_harvest writes these fields
    # on the actual wasted trays. waste_rows() reads them with original inputs.
    waste_reason = models.CharField(max_length=20, choices=WasteReason.choices, default=WasteReason.UNKNOWN)
    waste_notes = models.TextField(blank=True)
    location = models.CharField(max_length=255, blank=True)

    class Meta:
        # Date indexes serve analytics.py's seeding/waste filters; the existing
        # conditional uniqueness constraint still guards non-legacy tray labels.
        indexes = [models.Index(fields=["start"], name="tray_start_analytics"),
                   models.Index(fields=["wasted_on"], name="tray_waste_date_analytics")]
        constraints = [
            models.UniqueConstraint(
                fields=["name", "number"],
                condition=models.Q(legacy_number=False),
                name="unique_current_tray_number",
            ),
        ]

    @property
    def nameit(self):
        
        self.fname = str(self.name) + str(self.number)

    def save(self, *args, **kwargs):
        """Save a tray and derive its label/number consistently across all callers.

        Accepts Django Model.save arguments; returns None and writes the Tray.
        Creation/identity changes lock the target Plant and advance its persisted
        counter. Ordinary edits preserve numbers and legacy exceptions. Partial
        saves update the matching label/allocated number when identity changes.
        Called by tray creation, edit forms and admin; bulk updates bypass it.
        """
        using = kwargs.get("using") or router.db_for_write(type(self), instance=self)
        update_fields = kwargs.get("update_fields")
        if update_fields is not None:
            update_fields = set(update_fields)
            if not update_fields:
                return
        with transaction.atomic(using=using):
            previous = None
            if self.pk is not None and not self._state.adding:
                previous = type(self).objects.using(using).select_for_update().filter(pk=self.pk).values(
                    "name_id", "number", "legacy_number",
                ).first()
            # A partial save must use the identity that will actually be persisted.
            name_id = self.name_id
            number = self.number
            if previous and update_fields is not None:
                if not {"name", "name_id"} & update_fields:
                    name_id = previous["name_id"]
                if "number" not in update_fields:
                    number = previous["number"]
            changed = previous is None or (name_id, number) != (previous["name_id"], previous["number"])
            if changed:
                plant = Plant.objects.using(using).select_for_update().get(pk=name_id)
                # The persisted counter survives tray deletion and product changes.
                maximum = type(self).objects.using(using).filter(name_id=name_id).aggregate(
                    maximum=models.Max("number"),
                )["maximum"] or 0
                last = max(plant.last_tray_number, maximum)
                if previous is not None and name_id != previous["name_id"]:
                    number = last + 1
                elif number is None or number <= last:
                    number = last + 1
                self.number = number
                self.legacy_number = False
                Plant.objects.using(using).filter(pk=name_id).update(last_tray_number=number)
            elif previous:
                # Legacy exceptions are retained only while their identity is unchanged.
                self.legacy_number = previous["legacy_number"]
            plant_name = Plant.objects.using(using).get(pk=name_id).name
            self.fname = f"{plant_name} {number}"
            if update_fields is not None:
                update_fields.add("fname")
                if changed:
                    update_fields.update({"number", "legacy_number"})
                kwargs["update_fields"] = update_fields
            super().save(*args, **kwargs)


    def __str__(self):
            return f"{self.name} start:{self.start}"

    def serialize(self):
        # TODAY DATE 
        today = datetime.today()
        # CALCULATE DAYS COUNT OF CREATED TRAY
        days = datetime.date(today) - datetime.date(self.start)
        # CALCULATE END DATE 
        end = datetime.date(self.start) + timedelta(self.name.harvest)
        try:
            # IF TRAY IS HARVESTED ALREADY COLLECT DATA
            h = Harvest.objects.get(tray=self)
            harvest_weight = h.output
            harvest = True
            harvest_date = h.date
            harvest_id = h.pk
            dh = h.date - datetime.date(self.start)
        except Harvest.DoesNotExist:
            # IF TRAY NOT HARVESTED AND STILL ACTIVE 
            harvest_id = None
            harvest = False
            harvest_weight = None
            dh = None
            harvest_date = None
        return {
            # DATA TO RETURN FOR SERIALZATION 
            "fname": self.fname,
            "end": end,
            "days": days,
            "id": self.id,
            "name": self.name,
            "number": self.number,
            "medium": self.medium,
            "start": datetime.date(self.start),
            "medium_weight": self.medium_weight,
            "seeds_weight": self.seeds_weight,
            "harvest" : harvest,
            "harvest_weight": harvest_weight,
            "dh" : dh,
            "harvest_date" : harvest_date,
            "harvest_id": harvest_id,
            "location" : self.location
        }
    


class BulkHarvest(models.Model):
    # Set by save_bulk_harvest even when wasted_trays is zero. False preserves
    # unknown historical coverage; dashboards must not present it as known zero.
    waste_recorded = models.BooleanField(default=False, editable=False)
    Product = models.ForeignKey(Plant, blank=True, null=True, on_delete=models.SET_NULL)
    MediumMix = models.ForeignKey(Medium, blank=True, null=True, on_delete=models.SET_NULL)
    loose_grams = models.PositiveIntegerField(default=0, blank=True)
    discarded_grams = models.PositiveIntegerField(null=True, blank=True)
    discarded_on = models.DateField(null=True, blank=True)
    loose_medium_ml = models.PositiveIntegerField(default=0)
    loose_seed_grams = models.PositiveIntegerField(default=0)
    Trays = models.IntegerField()
    Harvestdate = models.DateField()
    PacksQtt = models.IntegerField()
    PacksWeight = models.IntegerField()
    MixWeight = models.IntegerField()
    MediumWeightpacks = models.IntegerField()
    MediumWeightMix = models.IntegerField()
    SeedsWeightPacks = models.IntegerField()
    SeedsWeightMix = models.IntegerField()

    class Meta:
        # scoped_bulks() selects historical output by this stored event date.
        indexes = [models.Index(fields=["Harvestdate"], name="bulk_date_analytics")]

    def __str__(self):
        return f" name:{self.Product} start:{self.Harvestdate} Mixweight:{self.MixWeight} Packswight:{self.PacksWeight} "


    def save(self, *args, material_totals=None, **kwargs):
        """Allocate batch inputs by harvested weight, retaining rounding remainders."""
        self.PacksWeight = self.PacksQtt * self.Product.packweight
        weight = self.PacksWeight + self.MixWeight + self.loose_grams
        if material_totals is None:
            material_totals = (self.Trays * self.Product.medium_weight,
                               self.Trays * self.Product.seeds)

        def allocate(total):
            """Round cumulative shares so all three destinations sum to the input."""
            if not weight:
                return 0, 0, 0
            packed = round(total * self.PacksWeight / weight)
            used = round(total * (self.PacksWeight + self.MixWeight) / weight)
            return packed, used - packed, total - used

        self.MediumWeightpacks, self.MediumWeightMix, self.loose_medium_ml = allocate(material_totals[0])
        self.SeedsWeightPacks, self.SeedsWeightMix, self.loose_seed_grams = allocate(material_totals[1])
        super().save(*args, **kwargs)

    def serialize(self):
        # Waste belongs to the batch but contributes no weight to the harvest.
        wasted = list(self.wasted_trays.all())
        # Total yield weight
        totalweight = self.PacksWeight + self.MixWeight + self.loose_grams
        totalmedium = self.MediumWeightpacks + self.MediumWeightMix + self.loose_medium_ml
        totalseeds = self.SeedsWeightPacks + self.SeedsWeightMix + self.loose_seed_grams

        return {
            # DATA TO RETURN FOR SERIALZATION 
            "id": self.pk,
            "product": self.Product,
            "medium": self.MediumMix,
            "trays_QTT": self.Trays,
            "selected_count": self.Trays + len(wasted),
            "wasted_count": len(wasted),
            "wasted_medium": sum(t.medium_weight for t in wasted),
            "wasted_seeds": sum(t.seeds_weight for t in wasted),
            "date": self.Harvestdate,
            "packs_QTT": self.PacksQtt,
            "packs_weight": self.PacksWeight,
            "mix_weight": self.MixWeight,
            "total_weight": totalweight,
            "loose_grams": self.loose_grams,
            "discarded_grams": self.discarded_grams,
            "discarded_on": self.discarded_on,
            "packs_medium": self.MediumWeightpacks,
            "mix_medium": self.MediumWeightMix,
            "total_medium" : totalmedium,
            "packs_seeds": self.SeedsWeightPacks,
            "mix_seeds" : self.SeedsWeightMix,
            "total_seeds" : totalseeds,
        }

class Harvest(models.Model):
    tray = models.OneToOneField(Tray, on_delete=models.CASCADE)
    date = models.DateField()
    output = models.IntegerField()  
    bulkh = models.ForeignKey(BulkHarvest, on_delete=models.CASCADE, null=True, blank=True)

    class Meta:
        # Harvest counts and duration/input totals use harvest date, not seeding.
        indexes = [models.Index(fields=["date"], name="harvest_date_analytics")]


# Discover R&D tables without including their inputs/outcomes in commercial queries.
from .research_models import Experiment, TestingTray, JournalEntry, JournalImage
  

    
