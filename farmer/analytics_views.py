"""HTTP adapter connecting farmer/urls.py to analytics services and templates.

GET filters enter AnalyticsFilterForm; only cleaned values reach analytics.py.
These views add navigation/pagination context and return HTML, not database writes
or a public API. login_required retains the application's existing access rules.
"""
from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.core.paginator import Paginator

from .analytics import production_dashboard, waste_dashboard
from .forms import AnalyticsFilterForm


def dashboard_response(request, kind):
    """Take an HttpRequest and internal kind ('waste'/'production'); return HTML.

    Valid filters produce a 200 response from the corresponding dashboard
    builder/template. Invalid inputs produce a 400 with form errors, without
    running analytics queries. Waste detail rows are paginated at 50 records;
    query strings preserve current filters when switching pages or crops.
    Called by the authenticated route wrappers below; no records are changed.
    """
    form = AnalyticsFilterForm(request.GET or {"period": "this_month", "group": "week"})
    context = {"filters": form, "dashboard_kind": kind}
    if form.is_valid():
        builder = waste_dashboard if kind == "waste" else production_dashboard
        context.update(builder(form.cleaned_data))
        context["selected_crop"] = form.cleaned_data.get("crop")
        crop_query = request.GET.copy()
        crop_query.pop("crop", None)
        crop_query.pop("page", None)
        context["crop_query"] = crop_query.urlencode()
        if kind == "waste":
            context["details_page"] = Paginator(context.pop("details"), 50).get_page(request.GET.get("page"))
            query = request.GET.copy()
            query.pop("page", None)
            context["pagination_query"] = query.urlencode()
        context.update(start=form.cleaned_data["start"], end=form.cleaned_data["end"], grouping=form.cleaned_data["group"])
        return render(request, f"farmer/{kind}.html", context)
    return render(request, f"farmer/{kind}.html", context, status=400)


@login_required
def waste(request):
    """Handle GET /waste from urls.py; return waste.html or redirect to login.

    Accepts an HttpRequest carrying date/crop/medium/reason/group/page parameters.
    Delegates validation, read-only aggregation and rendering to dashboard_response.
    """
    return dashboard_response(request, "waste")


@login_required
def analytics(request):
    """Handle GET /analytics; return production.html or redirect to login.

    Accepts date/crop/medium/group parameters in the HttpRequest. The service
    supplies all three tabs and the separately identified current snapshot.
    """
    return dashboard_response(request, "production")
