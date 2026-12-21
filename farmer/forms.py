from django import forms
from .models import *
from datetime import datetime
from uuid import uuid4

from django.utils.translation import gettext_lazy as _
from django.core.validators import MaxValueValidator, MinValueValidator


class Dnewplant (forms.ModelForm):
    id = forms.IntegerField(required=False)
    id.widget = id.hidden_widget()
    class Meta:
        model = Plant
        fields = "__all__"
 


class Dnewmedium (forms.ModelForm):
    id = forms.IntegerField(required=False)
    id.widget = id.hidden_widget()
    class Meta:
        model = Medium
        fields = ["name", "soil", "coco", "id"]

class Nharvest (forms.ModelForm):
    id = forms.IntegerField(required=False)
    id.widget = id.hidden_widget()
    class Meta:
        model = Harvest
        fields = ["tray", "date", "output", "id", "bulkh"]
        widgets = {
        'date': forms.SelectDateWidget(years=range(2023, 2030), attrs={'class':'toset', 'placeholder':'Select a date', 'type':'date'}),
        'tray': forms.HiddenInput(),
        'bulkh': forms.HiddenInput(),

        }

    def __init__(self, *args, **kwargs):
        super(Nharvest, self).__init__(*args, **kwargs)
        self.fields['date'].initial = datetime.now()


class Dnewtray(forms.ModelForm):
    id = forms.IntegerField(required=False)
    id.widget = id.hidden_widget()
    count = forms.IntegerField(min_value=1, initial=1, widget=forms.NumberInput(attrs={'class':'toset', 'placeholder':'How many tray'}),label=('QTT'))
    submission_id = forms.UUIDField(widget=forms.HiddenInput(), required=False)
    batch_selection = forms.CharField(widget=forms.HiddenInput(), required=False)
    class Meta:
        model = Tray
        fields = ["name", "medium", "seeds_weight", "medium_weight", "start", "count", "id"]
        widgets = {
        'start': forms.SelectDateWidget(years=range(2023, 2030), attrs={'class':'toset', 'placeholder':'Select a date', 'type':'date'}),
        'number': forms.HiddenInput(),
        }

    
    def __init__(self, *args, count=None, **kwargs):
        super(Dnewtray, self).__init__(*args, **kwargs)
        self.fields['submission_id'].required = self.instance.pk is None
        if not self.is_bound and self.instance.pk is None:
            self.initial['submission_id'] = uuid4()
        if count is not None:
            self.fields['count'].max_value = count
            self.fields['count'].widget.attrs['max'] = count
        self.fields['start'].initial = datetime.now()
        self.fields['medium'].initial = ['1']
        self.fields['name'].queryset = Plant.objects.filter(active=True)  # Only active mediums
        self.fields['medium'].queryset = Medium.objects.all()  # Show all Mediums
        self.fields['medium'].initial = Medium.objects.first()
        self.fields['count'].widget.attrs['min'] = 1



class Nbulkharvest(forms.ModelForm):
    """Validate a bulk-harvest POST before dfunctions/bulkharvest.py writes it.

    Takes the normal production fields plus wasted_trays, optional single reason/
    notes, or waste_breakdown JSON from waste_reasons.js. clean() produces
    waste_allocations: [{quantity: int, reason: stable code, notes: str}].
    These extra fields are not BulkHarvest columns; save_bulk_harvest assigns
    the validated metadata to individual Tray rows inside its transaction.
    """
    wasted_trays = forms.IntegerField(
        label="Wasted trays", initial=0, required=False, min_value=0,
        help_text="Included in the selected total.",
    )
    waste_reason = forms.ChoiceField(
        choices=Tray.WasteReason.choices, initial=Tray.WasteReason.UNKNOWN, required=False,
        help_text="Optional. Applies to all wasted trays unless you split the reasons below.",
    )
    waste_notes = forms.CharField(required=False, max_length=2000, widget=forms.Textarea(attrs={"rows": 2}))
    waste_breakdown = forms.JSONField(required=False, widget=forms.HiddenInput())

    class Meta:
        model = BulkHarvest
        fields = ["Product", "MediumMix", "Trays", "wasted_trays", "PacksQtt", "MixWeight", "Harvestdate"]

        widgets = {
            'Harvestdate': forms.SelectDateWidget(years=range(2023, 2030),attrs={'class':'toset', 'placeholder':'Select a date', 'type':'date'}),
            'Product': forms.HiddenInput(),
            'MediumMix': forms.HiddenInput(),
            }
    
    def __init__(self, *args, **kwargs):
        """Accept ModelForm arguments and configure the existing harvest controls.

        Produces the bound/unbound form used by index.html and the error renderer;
        this sets input presentation only, while clean() enforces all quantities.
        """
        super(Nbulkharvest, self).__init__(*args, **kwargs)
        self.fields['Harvestdate'].initial = datetime.now()
        self.fields["Trays"].label = "Total trays selected"
        self.fields['Trays'].widget.attrs['min'] = 1

    def clean(self):
        """Return cleaned fields plus normalized waste_allocations, or form errors.

        Consumes the fields Django has already parsed; an omitted single reason
        becomes Unknown. Split quantities must be positive integers summing to
        wasted_trays. This method validates only and never writes to the DB.
        create_bulk_harvest calls is_valid() before using its output.
        """
        cleaned_data = super().clean()
        trays = cleaned_data.get("Trays")
        packs_quantity = cleaned_data.get("PacksQtt")
        mix_weight = cleaned_data.get("MixWeight")

        if trays is not None and trays < 1:
            self.add_error("Trays", "Select at least one tray.")
        if packs_quantity is not None and packs_quantity < 0:
            self.add_error("PacksQtt", "Pack quantity cannot be negative.")
        if mix_weight is not None and mix_weight < 0:
            self.add_error("MixWeight", "Mix weight cannot be negative.")
        wasted = cleaned_data.get("wasted_trays") or 0
        cleaned_data["wasted_trays"] = wasted
        if trays is not None and wasted > trays:
            self.add_error("wasted_trays", "Waste cannot exceed the selected tray count.")
        elif trays == wasted:
            if packs_quantity or mix_weight:
                self.add_error(None, "Set packs and mix to zero when all trays are wasted.")
        elif packs_quantity == 0 and mix_weight == 0:
            self.add_error(None, "Harvest output must be greater than zero.")

        breakdown = cleaned_data.get("waste_breakdown")
        allocations = []
        if breakdown is not None and breakdown != []:
            if not isinstance(breakdown, list) or len(breakdown) > 100:
                self.add_error("waste_breakdown", "Use at most 100 waste reason rows.")
            else:
                for row in breakdown:
                    if not isinstance(row, dict):
                        self.add_error("waste_breakdown", "Invalid waste reason row.")
                        break
                    quantity = row.get("quantity")
                    reason = row.get("reason") or Tray.WasteReason.UNKNOWN
                    notes = row.get("notes", "")
                    if (type(quantity) is not int or quantity < 1
                            or reason not in Tray.WasteReason.values
                            or not isinstance(notes, str) or len(notes) > 2000):
                        self.add_error("waste_breakdown", "Each reason needs a positive whole tray count, a valid reason and notes up to 2000 characters.")
                        break
                    allocations.append({"quantity": quantity, "reason": reason, "notes": notes.strip()})
                if sum(row["quantity"] for row in allocations) != wasted:
                    self.add_error("waste_breakdown", "Reason quantities must equal the total wasted tray count.")
        elif wasted:
            allocations = [{"quantity": wasted,
                            "reason": cleaned_data.get("waste_reason") or Tray.WasteReason.UNKNOWN,
                            "notes": cleaned_data.get("waste_notes", "").strip()}]
        cleaned_data["waste_allocations"] = allocations

        return cleaned_data



class Reportfilter(forms.Form):
    type = forms.ChoiceField(widget=forms.Select(attrs={'class':'toset'}),label=('select type'),choices=(("All","All"),("Packs","Packs"),("Mix","Mix")))
    product = forms.ModelChoiceField(widget=forms.Select(attrs={'class':'toset'}), empty_label='All',required=False, queryset=Plant.objects.all())
    start = forms.DateField(widget=forms.SelectDateWidget(years=range(2023, 2030),attrs={'class': 'toset'}),label=('Starting'),initial=datetime.now())
    end = forms.DateField(widget=forms.SelectDateWidget(years=range(2023, 2030),attrs={'class': 'toset'}),label=('Ending'),initial=datetime.now())


class AnalyticsFilterForm(forms.Form):
    """Turn Waste/Analytics GET strings into the analytics service's filter dict.

    Produces inclusive date objects, grouping/reason codes and optional Plant/
    Medium instances. Historical inactive crops stay selectable. Used by
    analytics_views.dashboard_response; invalid data never reaches a builder.
    """
    from .analytics import PERIODS, GROUPS

    period = forms.ChoiceField(choices=PERIODS, required=False, initial="this_month")
    start = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))
    end = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))
    crop = forms.ModelChoiceField(queryset=Plant.objects.all().order_by("name"), required=False, empty_label="All crops")
    medium = forms.ModelChoiceField(queryset=Medium.objects.all().order_by("name"), required=False, empty_label="All growing media")
    reason = forms.ChoiceField(choices=[("", "All reasons"), *Tray.WasteReason.choices], required=False)
    group = forms.ChoiceField(label="Group charts by", choices=GROUPS, required=False, initial="week")

    def clean(self):
        """Return normalized filter values or attach user-facing date errors.

        Takes Django's parsed fields; presets replace submitted dates, whereas
        custom ranges require both dates. Also checks comparison/bucket bounds
        before analytics.py performs date arithmetic. No records are modified.
        """
        from .analytics import period_dates

        cleaned = super().clean()
        period = cleaned.get("period") or "this_month"
        cleaned["period"] = period
        cleaned["group"] = cleaned.get("group") or "week"
        if period == "custom":
            if not cleaned.get("start") or not cleaned.get("end"):
                self.add_error(None, "Choose both a start and end date for a custom period.")
            elif cleaned["start"] > cleaned["end"]:
                self.add_error("end", "End date must be on or after the start date.")
        elif period in dict(self.PERIODS):
            cleaned["start"], cleaned["end"] = period_dates(period)
        if cleaned.get("start") and cleaned.get("end") and cleaned["start"] <= cleaned["end"]:
            from .analytics import bucket_start, previous_period
            from datetime import date

            if (cleaned["end"] - cleaned["start"]).days > 36600:
                self.add_error(None, "Choose a date range of at most 100 years.")
            try:
                prior_start, _ = previous_period(cleaned["start"], cleaned["end"])
                bucket_start(cleaned["start"], cleaned["group"])
                bucket_start(prior_start, cleaned["group"])
                if cleaned["end"] == date.max:
                    raise OverflowError
            except OverflowError:
                self.add_error(None, "These dates cannot support an equivalent previous-period comparison.")
        return cleaned

