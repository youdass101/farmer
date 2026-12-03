from django.db import models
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
    name = models.ForeignKey(Plant, on_delete=models.PROTECT)
    number = models.IntegerField()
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
    location = models.CharField(max_length=255, blank=True)

    @property
    def nameit(self):
        
        self.fname = str(self.name) + str(self.number)

    def save(self, *args, **kwargs):
          self.nameit
          super(Tray, self).save(*args, **kwargs)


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
  

    
