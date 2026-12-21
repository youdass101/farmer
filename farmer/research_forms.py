"""Validated R&D inputs used by research_views and transactional research_services.

Crop/media choices reuse the commercial catalogs; no form writes commercial
production. Optional numeric blanks stay None, preserving unknown measurements.
"""
from datetime import timedelta
from django import forms
from django.utils import timezone
from .models import Experiment, TestingTray, JournalEntry, JournalImage, Plant, Tray
from .analytics import local_date

DATE = {"type": "date"}
MEASUREMENT_LABELS = {
    "seed_grams": "Seed quantity (g)", "medium_ml": "Growing medium (mL)",
    "soaking_hours": "Soaking duration (hours)", "temperature_c": "Temperature (°C)",
    "humidity_percent": "Relative humidity (%)", "water_ph": "Water pH",
    "water_ec": "Water EC (mS/cm)", "water_ml": "Water quantity (mL)",
    "germination_percent": "Germination (%)", "light_hours": "Light duration (hours)",
    "applied_weight_kg": "Applied weight (kg)", "harvest_grams": "Harvest weight (g)",
    "final_germination": "Final germination (%)",
}


class ExperimentForm(forms.ModelForm):
    """Take experiment POST fields; produce an unsaved/validated Experiment form."""
    class Meta:
        model = Experiment
        fields = ["name", "crop", "objective", "problem", "expected_outcome", "start_date", "status", "notes"]
        widgets = {"start_date": forms.DateInput(attrs=DATE), "problem": forms.Textarea(attrs={"rows": 2}),
                   "expected_outcome": forms.Textarea(attrs={"rows": 2}), "notes": forms.Textarea(attrs={"rows": 3})}

    def clean(self):
        """Keep a populated experiment's crop fixed; completion uses a separate form."""
        values = super().clean()
        if self.instance.pk:
            original = Experiment.objects.get(pk=self.instance.pk)
            if original.trays.exists():
                if values.get("crop") and original.crop_id != values["crop"].pk:
                    self.add_error("crop", "The crop cannot change after testing trays are attached.")
                if values.get("start_date") and original.start_date != values["start_date"]:
                    self.add_error("start_date", "The start date cannot change after testing trays are attached.")
            if original.status == Experiment.Status.COMPLETED:
                self.add_error(None, "Completed experiments retain their recorded parameters and results.")
        if values.get("status") == Experiment.Status.COMPLETED:
            self.add_error("status", "Use Complete experiment to record the conclusion and outcome.")
        if values.get("start_date") and values["start_date"] > timezone.localdate() and values.get("status") != Experiment.Status.PLANNED:
            self.add_error("status", "Future experiments must use Planned status.")
        return values


class TestingTrayForm(forms.ModelForm):
    """Create one/many identical initial trays; varied methods use separate submissions.

    Actual quantities are optional snapshots, never copied from changing defaults.
    The service validates the selected parent again under a lock before writing.
    """
    tray_count = forms.IntegerField(min_value=1, max_value=100, initial=1, label="Number of testing trays")

    class Meta:
        model = TestingTray
        fields = ["experiment", "label", "is_control", "crop", "seed_supplier", "seed_lot", "seed_grams",
                  "medium", "medium_ml", "seeded_on", "soaking_hours", "covering_method", "pressure_conditions", "initial_notes"]
        labels = MEASUREMENT_LABELS
        widgets = {"seeded_on": forms.DateInput(attrs=DATE), "initial_notes": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        """Accept ModelForm arguments; restrict parents to non-completed experiments."""
        super().__init__(*args, **kwargs)
        self.fields["experiment"].queryset = Experiment.objects.exclude(status=Experiment.Status.COMPLETED).order_by("-start_date", "name")

    def clean(self):
        """Require matching parent crop/date; unknown optional parameters stay blank."""
        values = super().clean()
        parent, crop, seeded = values.get("experiment"), values.get("crop"), values.get("seeded_on")
        if parent and crop and parent.crop_id != crop.pk:
            self.add_error("crop", "Testing trays must use their experiment's crop.")
        if parent and seeded and seeded < parent.start_date:
            self.add_error("seeded_on", "Seeding cannot precede the experiment start date.")
        if seeded and seeded > timezone.localdate():
            self.add_error("seeded_on", "Record actual seeding dates through today; future experiments can be planned separately.")
        return values


class MultipleImageInput(forms.ClearableFileInput):
    """Let the browser submit multiple files; server-side decoding remains mandatory."""
    allow_multiple_selected = True


class MultipleImageField(forms.FileField):
    """Return a list of uploaded files for the image-validation service."""
    widget = MultipleImageInput(attrs={"accept": "image/jpeg,image/png,image/webp"})

    def clean(self, data, initial=None):
        """Normalize one/many File objects; reject excessive batches before decoding."""
        files = data if isinstance(data, (list, tuple)) else [data] if data else []
        if len(files) > 10:
            raise forms.ValidationError("Upload at most 10 images per entry.")
        return [super(MultipleImageField, self).clean(item, initial) for item in files]


class JournalForm(forms.ModelForm):
    """Quick note plus optional conditions/images, consumed by save_journal()."""
    images = MultipleImageField(required=False, label="Photos (optional)")
    camera_image = forms.FileField(required=False, label="Take a photo (supported mobile devices)",
                                   widget=forms.FileInput(attrs={"accept": "image/*", "capture": "environment"}))
    image_description = forms.CharField(max_length=300, required=False, label="Description for new photos (optional)")

    class Meta:
        model = JournalEntry
        fields = ["observed_at", "kind", "notes", "temperature_c", "humidity_percent", "water_source",
                  "water_ph", "water_ec", "water_ml", "germination_percent", "light_hours", "light_intensity",
                  "light_unit", "covering_method", "applied_weight_kg", "visible_mold", "pests_present", "plant_health"]
        labels = MEASUREMENT_LABELS
        widgets = {"observed_at": forms.DateTimeInput(format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"}),
                   "notes": forms.Textarea(attrs={"rows": 3}), "plant_health": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, tray, **kwargs):
        """Take a required TestingTray, binding date validation to its original seeding."""
        self.tray = tray
        super().__init__(*args, **kwargs)
        self.instance.tray = tray

    def clean(self):
        """Return normalized observations; require content and valid historical dates."""
        values = super().clean()
        observed = values.get("observed_at")
        if observed and local_date(observed) < self.tray.seeded_on:
            self.add_error("observed_at", "An observation cannot precede seeding (Day 0).")
        if observed and observed > timezone.now() + timedelta(minutes=5):
            self.add_error("observed_at", "Observations cannot be dated in the future.")
        if values.get("light_intensity") is not None and not values.get("light_unit"):
            self.add_error("light_unit", "Select a unit for measured light intensity.")
        content = [values.get(key) for key in self.Meta.fields if key not in {"observed_at", "kind"}]
        if not any(value is not None and value != "" for value in content) and not values.get("images") and not values.get("camera_image"):
            self.add_error("notes", "Add a note, measurement or photo before saving.")
        return values


class TrayCompletionForm(forms.ModelForm):
    """Take a harvested/wasted outcome without touching any commercial records."""
    waste_reason = forms.ChoiceField(choices=[("", "Select when wasted"), *Tray.WasteReason.choices], required=False)

    class Meta:
        model = TestingTray
        fields = ["status", "completed_on", "harvest_grams", "final_germination", "final_quality", "waste_reason", "final_observations"]
        labels = MEASUREMENT_LABELS
        widgets = {"completed_on": forms.DateInput(attrs=DATE), "final_observations": forms.Textarea(attrs={"rows": 3})}

    def clean(self):
        """Require a dated terminal outcome, rejecting incompatible harvest/waste data."""
        values = super().clean()
        status, completed, weight = values.get("status"), values.get("completed_on"), values.get("harvest_grams")
        if status not in {TestingTray.Status.HARVESTED, TestingTray.Status.WASTED}:
            self.add_error("status", "Choose harvested or wasted.")
        if not completed or completed < self.instance.seeded_on or completed > timezone.localdate():
            self.add_error("completed_on", "Choose a completion date from seeding through today.")
        if status == TestingTray.Status.HARVESTED and weight is None:
            self.add_error("harvest_grams", "Record the measured harvest weight, including zero if confirmed.")
        if status == TestingTray.Status.WASTED:
            if weight not in (None, 0):
                self.add_error("harvest_grams", "Wasted trays cannot have harvest output.")
            if not values.get("waste_reason"):
                self.add_error("waste_reason", "Choose a waste reason, or Unknown.")
        elif values.get("waste_reason"):
            self.add_error("waste_reason", "Waste reasons apply only to wasted trays.")
        return values


class ExperimentCompletionForm(forms.ModelForm):
    """Record a human-authored result once all attached trays have terminal outcomes."""
    class Meta:
        model = Experiment
        fields = ["completed_on", "conclusion", "outcome", "recommended_method", "another_experiment"]
        widgets = {"completed_on": forms.DateInput(attrs=DATE), "conclusion": forms.Textarea(attrs={"rows": 3}),
                   "recommended_method": forms.Textarea(attrs={"rows": 3})}

    def clean(self):
        """Require a result/date; avoid claiming completion while trays are growing."""
        values = super().clean()
        if not values.get("outcome"):
            self.add_error("outcome", "Select successful, unsuccessful or inconclusive.")
        completed = values.get("completed_on")
        if not completed or completed < self.instance.start_date or completed > timezone.localdate():
            self.add_error("completed_on", "Choose a completion date from the experiment start through today.")
        if self.instance.trays.filter(status=TestingTray.Status.GROWING).exists():
            self.add_error(None, "Complete the growing testing trays first.")
        if completed and self.instance.trays.filter(completed_on__gt=completed).exists():
            self.add_error("completed_on", "Experiment completion cannot precede its tray outcomes.")
        return values


class ImageDescriptionForm(forms.ModelForm):
    """Edit one attachment's optional description; the file/observation stays fixed."""
    class Meta:
        model = JournalImage
        fields = ["description"]


class ExperimentResultsForm(forms.ModelForm):
    """Revise a completed experiment's human result without changing initial parameters."""
    class Meta:
        model = Experiment
        fields = ["conclusion", "outcome", "recommended_method", "another_experiment"]
        widgets = {"conclusion": forms.Textarea(attrs={"rows": 3}), "recommended_method": forms.Textarea(attrs={"rows": 3})}

    def clean(self):
        """Keep an explicit successful/unsuccessful/inconclusive outcome on later review."""
        values = super().clean()
        if not values.get("outcome"):
            self.add_error("outcome", "Select successful, unsuccessful or inconclusive.")
        return values


class ResearchFilterForm(forms.Form):
    """Validate dashboard scope; dates apply to experiment starts/tray seeding."""
    crop = forms.ModelChoiceField(queryset=Plant.objects.all().order_by("name"), required=False, empty_label="All crops")
    status = forms.ChoiceField(choices=[("", "All experiment statuses"), *Experiment.Status.choices], required=False)
    start = forms.DateField(required=False, widget=forms.DateInput(attrs=DATE))
    end = forms.DateField(required=False, widget=forms.DateInput(attrs=DATE))
    objective = forms.CharField(max_length=255, required=False)

    def clean(self):
        """Reject reversed date ranges before services construct database filters."""
        values = super().clean()
        if values.get("start") and values.get("end") and values["start"] > values["end"]:
            self.add_error("end", "End date must be on or after the start date.")
        return values
