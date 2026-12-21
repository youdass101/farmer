"""Authenticated R&D HTTP routes connecting forms/services to reusable templates.

The farm's existing shared-user access model applies. All mutations require POST
and CSRF; images are read through authorized IDs, never arbitrary file paths.
Forms use research_form context to avoid duplicating the layout's commercial form.
"""
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from .models import Experiment, TestingTray, JournalEntry, JournalImage
from .research_forms import (ExperimentForm, TestingTrayForm, JournalForm, ResearchFilterForm,
                             TrayCompletionForm, ExperimentCompletionForm, ImageDescriptionForm, ExperimentResultsForm)
from .research_services import (ResearchValidationError, save_experiment, create_testing_trays,
                                save_journal, complete_tray, complete_experiment, dashboard_context,
                                comparison_context, measurement_rows, save_experiment_results)


def form_response(request, form, title, back_url, *, journal=False, status=200):
    """Take bound/unbound form and navigation; return generic R&D form HTML.

    Journal quick fields stay visible; structured measurements are grouped in an
    optional section. Services own validation/persistence, never the template.
    """
    context = {"research_form": form, "page_title": title, "back_url": back_url, "journal_form": journal}
    if journal:
        context["quick_fields"] = [form[key] for key in ("observed_at", "kind", "notes")]
        context["measurement_fields"] = [form[key] for key in form.Meta.fields if key not in {"observed_at", "kind", "notes"}]
        context["photo_fields"] = [form[key] for key in ("images", "camera_image", "image_description")]
    return render(request, "farmer/research/form.html", context, status=status)


@login_required
@require_http_methods(["GET"])
def dashboard(request):
    """Take optional GET filters; return scoped R&D KPIs, lists and input consumption."""
    filters = ResearchFilterForm(request.GET)
    context = {"filters": filters}
    if not filters.is_valid():
        return render(request, "farmer/research/dashboard.html", context, status=400)
    context.update(dashboard_context(filters.cleaned_data))
    context["experiment_page"] = Paginator(context.pop("experiments"), 20).get_page(request.GET.get("epage"))
    context["tray_page"] = Paginator(context.pop("testing_trays"), 20).get_page(request.GET.get("tpage"))
    query = request.GET.copy()
    query.pop("epage", None)
    query.pop("tpage", None)
    context["page_query"] = query.urlencode()
    return render(request, "farmer/research/dashboard.html", context)


@login_required
@require_http_methods(["GET", "POST"])
def experiment_form(request, pk=None):
    """Create/edit initial experiment information; completed parameters stay retained."""
    experiment = get_object_or_404(Experiment, pk=pk) if pk else None
    back = experiment.get_absolute_url() if experiment else "/research"
    if request.method == "POST":
        try:
            saved = save_experiment(request.POST, experiment)
            return redirect("research-experiment", pk=saved.pk)
        except ResearchValidationError as error:
            return form_response(request, error.form, "Experiment information", back, status=400)
    return form_response(request, ExperimentForm(instance=experiment), "Edit experiment" if experiment else "New experiment", back)


@login_required
@require_http_methods(["GET"])
def experiment_detail(request, pk):
    """Return one experiment and paginated linked trays; no parameters are inferred."""
    experiment = get_object_or_404(Experiment.objects.select_related("crop"), pk=pk)
    trays = experiment.trays.select_related("crop", "medium").order_by("pk")
    return render(request, "farmer/research/experiment.html", {"experiment": experiment,
                  "tray_page": Paginator(trays, 30).get_page(request.GET.get("page"))})


@login_required
@require_http_methods(["GET", "POST"])
def tray_create(request):
    """Take optional parent prefill; create standalone or grouped actual testing trays."""
    initial = {}
    if request.GET.get("experiment"):
        try:
            parent_id = int(request.GET["experiment"])
        except ValueError:
            raise Http404("Invalid experiment.")
        parent = get_object_or_404(Experiment, pk=parent_id)
        initial = {"experiment": parent.pk, "crop": parent.crop_id}
    if request.method == "POST":
        try:
            trays = create_testing_trays(request.POST, request.user)
            if len(trays) > 1 and trays[0].experiment_id:
                return redirect("research-experiment", pk=trays[0].experiment_id)
            return redirect("research-tray", pk=trays[0].pk)
        except ResearchValidationError as error:
            return form_response(request, error.form, "New testing trays", "/research", status=400)
    return form_response(request, TestingTrayForm(initial=initial), "New testing trays", "/research")


@login_required
@require_http_methods(["GET"])
def tray_detail(request, pk):
    """Return initial snapshots, final result and a chronological paginated journal."""
    tray = get_object_or_404(TestingTray.objects.select_related("crop", "medium", "experiment"), pk=pk)
    entries = tray.entries.select_related("tray").prefetch_related("images")
    page = Paginator(entries, 30).get_page(request.GET.get("page"))
    timeline = [{"entry": entry, "measurements": measurement_rows(entry)} for entry in page]
    return render(request, "farmer/research/tray.html", {"tray": tray, "entry_page": page, "timeline": timeline})


@login_required
@require_http_methods(["GET", "POST"])
def journal_form(request, tray_pk, pk=None):
    """Take note/optional measurements and files; persist through save_journal()."""
    tray = get_object_or_404(TestingTray, pk=tray_pk)
    entry = get_object_or_404(JournalEntry, pk=pk, tray=tray) if pk else None
    back = tray.get_absolute_url()
    if request.method == "POST":
        try:
            save_journal(request.POST, request.FILES, tray, request.user, entry)
            return redirect("research-tray", pk=tray.pk)
        except ResearchValidationError as error:
            return form_response(request, error.form, "Journal observation", back, journal=True, status=400)
    return form_response(request, JournalForm(instance=entry, tray=tray), "Edit observation" if entry else "Quick observation", back, journal=True)


@login_required
@require_http_methods(["GET", "POST"])
def journal_delete(request, pk):
    """Confirm/delete one entry; cascade image cleanup happens only after DB commit."""
    entry = get_object_or_404(JournalEntry.objects.select_related("tray"), pk=pk)
    if request.method == "POST":
        with transaction.atomic():
            TestingTray.objects.select_for_update().get(pk=entry.tray_id)
            entry.delete()
        return redirect("research-tray", pk=entry.tray_id)
    return render(request, "farmer/research/confirm.html", {"page_title": "Delete journal entry?",
                  "description": "This removes the observation and all of its photos.", "back_url": entry.tray.get_absolute_url()})


@login_required
@require_http_methods(["GET", "POST"])
def tray_complete(request, pk):
    """Record a dated experimental harvest/waste result, separate from commercial stock."""
    tray = get_object_or_404(TestingTray, pk=pk)
    if request.method == "POST":
        try:
            complete_tray(request.POST, tray, request.user)
            return redirect("research-tray", pk=tray.pk)
        except ResearchValidationError as error:
            return form_response(request, error.form, "Record tray outcome", tray.get_absolute_url(), status=400)
    form = TrayCompletionForm(instance=tray, initial={"completed_on": timezone.localdate()})
    return form_response(request, form, "Record tray outcome", tray.get_absolute_url())


@login_required
@require_http_methods(["GET", "POST"])
def experiment_complete(request, pk):
    """Record a human-authored completed experiment result; no automatic conclusions."""
    experiment = get_object_or_404(Experiment, pk=pk)
    if request.method == "POST":
        try:
            complete_experiment(request.POST, experiment)
            return redirect("research-experiment", pk=experiment.pk)
        except ResearchValidationError as error:
            return form_response(request, error.form, "Complete experiment", experiment.get_absolute_url(), status=400)
    form = ExperimentCompletionForm(instance=experiment, initial={"completed_on": timezone.localdate()})
    return form_response(request, form, "Complete experiment", experiment.get_absolute_url())


@login_required
@require_http_methods(["GET"])
def comparison(request, pk):
    """Compare one page of experiment trays, using prefetched observations and no AI."""
    experiment = get_object_or_404(Experiment.objects.select_related("crop"), pk=pk)
    trays = experiment.trays.select_related("medium").prefetch_related("entries").order_by("pk")
    page = Paginator(trays, 10).get_page(request.GET.get("page"))
    return render(request, "farmer/research/comparison.html", {"experiment": experiment, "tray_page": page,
                  **comparison_context(page.object_list)})


@login_required
@require_http_methods(["GET", "POST"])
def experiment_results(request, pk):
    """Allow later human result review, while keeping completed experiment dates fixed."""
    experiment = get_object_or_404(Experiment, pk=pk, status=Experiment.Status.COMPLETED)
    if request.method == "POST":
        try:
            save_experiment_results(request.POST, experiment)
            return redirect("research-experiment", pk=experiment.pk)
        except ResearchValidationError as error:
            return form_response(request, error.form, "Review experiment results", experiment.get_absolute_url(), status=400)
    return form_response(request, ExperimentResultsForm(instance=experiment), "Review experiment results", experiment.get_absolute_url())


@login_required
@require_http_methods(["GET"])
def image(request, pk, thumbnail=False):
    """Return a private JPEG by attachment ID; anonymous users must log in first."""
    attachment = get_object_or_404(JournalImage, pk=pk)
    field = attachment.thumbnail if thumbnail else attachment.image
    try:
        response = FileResponse(field.open("rb"), content_type="image/jpeg", filename=f"research-{attachment.pk}.jpg")
    except FileNotFoundError:
        raise Http404("This photo is unavailable.")
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@login_required
@require_http_methods(["GET", "POST"])
def image_edit(request, pk):
    """Edit one photo's description; preserve its original entry/tray association."""
    attachment = get_object_or_404(JournalImage.objects.select_related("entry__tray"), pk=pk)
    form = ImageDescriptionForm(request.POST if request.method == "POST" else None, instance=attachment)
    if request.method == "POST" and form.is_valid():
        form.save()
        return redirect("research-tray", pk=attachment.entry.tray_id)
    return form_response(request, form, "Photo description", attachment.entry.tray.get_absolute_url(), status=400 if form.errors else 200)


@login_required
@require_http_methods(["GET", "POST"])
def image_delete(request, pk):
    """Confirm/remove one attachment only; preserve its journal entry and other photos."""
    attachment = get_object_or_404(JournalImage.objects.select_related("entry__tray"), pk=pk)
    if request.method == "POST":
        attachment.delete()
        return redirect("research-tray", pk=attachment.entry.tray_id)
    return render(request, "farmer/research/confirm.html", {"page_title": "Remove this photo?",
                  "description": "The journal entry and its other photos remain.", "back_url": attachment.entry.tray.get_absolute_url()})
