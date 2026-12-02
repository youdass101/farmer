from django import forms
from django.db import transaction
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.http import HttpResponseBadRequest
from django.shortcuts import render
from django.http import HttpResponseRedirect
from django.urls import reverse
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
import json
from .dfunctions.bulkharvest import BulkHarvestValidationError, create_bulk_harvest
from .dfunctions.trays import TrayValidationError, create_trays, load_batch_form, edit_batch
from .dfunctions.edititems import *
from .models import *
from .forms import *
from datetime import datetime

# INDEX PAGE LOAD TRAYS 

def traylist(request):
    if not request.user.is_authenticated:
        return HttpResponseRedirect(reverse("login"))
    else:
        if request.method == "GET":
            # GET ALL active CREATED TRAYS
            data = trayser("active")
            # SEND DATA TO HTML INDEX PAGE
            return render(request, "farmer/traylist.html", {"cd":data["cd"], "form": Dnewtray(),
                                                      "data":data["active"], "count":len(data["active"]),
                                                        "harvestform": Nharvest })
        if request.method == "POST":
            if request.POST.get("type") == "waste":
                return waste_trays(request)
            # bulk delete by checkbox
            if request.POST["type"] == "bulkdelete":
                listdel = request.POST.getlist('dbid')
                for i in listdel:
                    uitem = updateitem(({'type':'delete', 'id': i}), Tray, Dnewmedium)
                return HttpResponseRedirect(reverse("traylist"))    

            # Create new Tray
            if request.POST["type"] =="new":
                try:
                    create_trays(request.POST, request.user)
                except TrayValidationError as error:
                    return render(request, "farmer/traylist.html", {
                        "form": error.form, "error": str(error),
                        "data": trayser("active")["active"], "harvestform": Nharvest,
                    }, status=400)
                return HttpResponseRedirect(reverse("traylist"))
            # Filter Active trays by something
            elif request.POST["type"] == "filter":
                filter = request.POST
                data = filter_tray(Tray, filter, "active")
                return render(request, "farmer/traylist.html", {"cd":data["cd"], "form": Dnewtray(),
                                                        "data":data["active"], "count":len(data["active"]),
                                                            "harvestform": Nharvest })
                
            # Edit, fetch data or delete
            else:
                uitem = updateitem(request.POST, Tray, Dnewtray)

            if uitem == True:
                return HttpResponseRedirect(reverse("index"))    
            if uitem == False:
                return render(request, "farmer/traylist.html",{"error": "SOMETHING WENT WRONG"})

            
            # Load edit form
            data = trayser("active")

            return render(request, "farmer/traylist.html", {"cd":data["cd"], "form": Dnewtray(), "data":data["active"], 
                                                        "count":len(data["active"]), "editform":uitem['editform'],
                                                        "harvestform": Nharvest})

def index(request):
    if not request.user.is_authenticated:
        return HttpResponseRedirect(reverse("login"))
    else:
        # TODAY DATE 
        todayu = str(datetime.date(datetime.today()))

        if request.method == "GET":
            data = groupingtrays()
            # RETURN GROUPED DATA TO ANALYTIC PAGE 
            return render(request, "farmer/index.html", {"data":data, "form": Dnewtray(), "todayu": todayu, "bulkharvest":Nbulkharvest })
        
        if request.method == "POST":
            if request.POST["type"]=="new":
                try:
                    create_trays(request.POST, request.user)
                except TrayValidationError as error:
                    return render(request, "farmer/index.html", {
                        "data": groupingtrays(), "form": error.form,
                        "todayu": todayu, "bulkharvest": Nbulkharvest,
                    }, status=400)
                return HttpResponseRedirect(reverse("index"))
            
            elif request.POST["type"]=="loadedit":
                try:
                    editform = load_batch_form(request.POST.get('id', ''))
                except ValueError as error:
                    return JsonResponse({"error": str(error)}, status=400)
                data = groupingtrays()
                return render(request, "farmer/index.html", {"data":data,"editform": editform,
                                                                "form": Dnewtray(), "todayu": todayu, "bulkharvest":Nbulkharvest })
            else:
                try:
                    edit_batch(request.POST)
                except TrayValidationError as error:
                    return render(request, "farmer/index.html", {
                        "data": groupingtrays(), "form": Dnewtray(), "editform": error.form,
                        "todayu": todayu, "bulkharvest": Nbulkharvest,
                    }, status=400)
                return HttpResponseRedirect(reverse("index"))

        


# PLANTS 
@login_required
def plants(request):
    if request.method == "GET":
        plantslist = Plant.objects.filter(active=True)
        return render(request, "farmer/plants.html", {"form": Dnewplant(), "data": plantslist})

    if request.content_type == "application/json":
        try:
            payload = json.loads(request.body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JsonResponse({"error": "Invalid JSON payload."}, status=400)

        if payload.get("type") != "fetch":
            return JsonResponse({"error": "Unsupported request type."}, status=400)

        try:
            plant = Plant.objects.get(id=payload.get("data"))
        except (TypeError, ValueError):
            return JsonResponse({"error": "Invalid plant ID."}, status=400)
        except Plant.DoesNotExist:
            return JsonResponse({"error": "Plant not found."}, status=404)

        return JsonResponse({"result": [plant.seeds, plant.medium_weight]}, status=201)

    if request.POST.get("type") == "filter":
        data = filter_data(Plant, request.POST)
        return render(request, "farmer/plants.html", {"form": Dnewplant(), "data": data})

    uitem = updateitem(request.POST, Plant, Dnewplant)
    if uitem == True:
        return HttpResponseRedirect("plants")
    if uitem == False:
        return render(request, "farmer/plants.html", {"error": "SOMETHING WENT WRONG"})
    return render(request, "farmer/plants.html", uitem)


# MEDIUM PAGE 
@login_required
def medium(request):
    # LOADING DATA AND PAGE
    if request.method == "GET":
        mediumlist = Medium.objects.all()
        return render(request, "farmer/medium.html", {"form": Dnewmedium(), "data": mediumlist})
    
    # FETCH, EDIT, DELETE OBJECT
    if request.method == "POST":
        if request.POST['type'] == "filter":
                data = filter_data(Medium, request.POST)
                return render(request, "farmer/medium.html", {"form": Dnewmedium(), "data": data})
      
        else:
            uitem = updateitem(request.POST, Medium, Dnewmedium)

    if uitem == True:
        return HttpResponseRedirect("medium")
    
    if uitem == False:
        return render(request, "farmer/medium.html",{"error": "SOMETHING WENT WRONG"})

    return render(request, "farmer/medium.html", uitem)


def render_bulk_harvest_error(request, form):
    return render(request, "farmer/index.html", {
        "data": groupingtrays(),
        "form": Dnewtray(),
        "todayu": str(datetime.date(datetime.today())),
        "bulkharvest": form,
        "bulk_tray_ids": request.POST.get("id", ""),
    }, status=400)


@login_required
def harvest(request):
    if request.method == "POST":
        if request.POST.get("type") == "bulknew":
            try:
                create_bulk_harvest(request.POST.copy())
            except BulkHarvestValidationError as error:
                return render_bulk_harvest_error(request, error.form)
            return HttpResponseRedirect(reverse("index"))

        uitem = updateitem(request.POST, Harvest, Nharvest)
        if uitem == True:
            return HttpResponseRedirect(reverse("index"))
        if uitem == False:
            return render(request, "farmer/index.html",{"error": "SOMETHING WENT WRONG"})            
    

@login_required
def history(request):
    if request.method == "GET":
        # # LOAD HISTORY PAGE 
        data = trayser("Inactive")
        # SEND DATA TO HTML PAGE 
        return render(request, "farmer/history.html", {"data":data['active']})
    if request.method == "POST":

        if request.POST["type"] == "bulkdelete":
            listdel = request.POST.getlist('dbid')
            for i in listdel:
                updateitem({'type': 'delete', 'id':i}, Harvest, Nharvest)
            return HttpResponseRedirect(reverse("history")) 
        elif request.POST["type"] == "filter":
            filter = request.POST
            data = filter_tray(Tray, filter, "inactive")
            return render(request, "farmer/history.html", {"data":data['active']})

        uitem = updateitem(request.POST, Harvest, Nharvest)

        if uitem == True:
            return HttpResponseRedirect(reverse("history")) 
        if uitem == False:
            return render(request, "farmer/index.html",{"error": "SOMETHING WENT WRONG"})
        
        # load edit form
        data = trayser("inactive")
        return render(request, "farmer/history.html", {"data":data['active'],"editform":uitem["editform"] })





@login_required
def report(request):
    medium = 0
    totalyield = 0
    discarded_trays = Tray.objects.filter(wasted_on__isnull=False).select_related("name", "medium").order_by("-wasted_on", "-pk")
    waste_rows = discarded_trays[:10]
    allbulk = BulkHarvest.objects.order_by("-Harvestdate", "-pk")[:10]
    report_filter = None
    form = Reportfilter()
    status = 200

    if request.method == "POST":
        if request.POST.get("type") == "delete":
            deleted = updateitem(request.POST, BulkHarvest, Nbulkharvest)
            if deleted:
                return HttpResponseRedirect(reverse("report"))
            return render(request, "farmer/report.html", {"error": "SOMETHING WENT WRONG"}, status=400)

        form = Reportfilter(request.POST)
        if form.is_valid():
            report_type = form.cleaned_data["type"]
            product = form.cleaned_data["product"]
            start = form.cleaned_data["start"]
            end = form.cleaned_data["end"]
            report_filter = {"type": report_type, "product": product, "start": start, "end": end}

            allbulk = BulkHarvest.objects.filter(Harvestdate__range=[start, end])
            if product:
                allbulk = allbulk.filter(Product=product)

            waste_rows = discarded_trays.filter(wasted_on__range=[start, end])
            if product:
                waste_rows = waste_rows.filter(name=product)

            if report_type == "Mix":
                totals = allbulk.aggregate(
                    medium=models.Sum("MediumWeightMix"),
                    totalyield=models.Sum("MixWeight"),
                )
                medium = totals["medium"] or 0
                totalyield = totals["totalyield"] or 0
        else:
            allbulk = BulkHarvest.objects.none()
            status = 400

    data = [row.serialize() for row in allbulk]
    return render(request, "farmer/report.html", {
        "data": data,
        "fform": form,
        "filter": report_filter,
        "medium": medium,
        "totalyield": totalyield,
        "rff": form,
        "waste_rows": waste_rows,
    }, status=status)



@login_required
@require_POST
@transaction.atomic
def waste_trays(request):
    """Close exactly the checked growing trays, retaining their recorded inputs."""
    try:
        ids = [int(value) for value in request.POST.getlist("dbid")]
        date = forms.DateField().clean(request.POST.get("date"))
    except (ValueError, forms.ValidationError):
        return HttpResponseBadRequest("Select trays and a valid discard date.")
    trays = list(Tray.objects.select_for_update().filter(pk__in=ids).order_by("pk"))
    if not trays or len(trays) != len(ids) or date > timezone.localdate():
        return HttpResponseBadRequest("Check the tray selection and discard date.")
    if any(t.wasted_on or date < t.start.date() for t in trays) or Harvest.objects.filter(tray_id__in=ids).exists():
        return HttpResponseBadRequest("These trays are no longer active or the date precedes seeding.")
    Tray.objects.filter(pk__in=ids).update(wasted_on=date)
    return HttpResponseRedirect(reverse("traylist"))


@login_required
@require_POST
def close_loose_crop(request, pk):
    """Record the final weighed discard once, without recalculating harvest costs."""
    try:
        grams = forms.IntegerField(min_value=0).clean(request.POST.get("grams"))
        date = forms.DateField().clean(request.POST.get("date"))
    except forms.ValidationError:
        return HttpResponseBadRequest("Enter a whole number of grams and a discard date.")
    batch = BulkHarvest.objects.filter(pk=pk, loose_grams__gt=0, loose_grams__gte=grams,
                                       Harvestdate__lte=date, discarded_on__isnull=True)
    if date > timezone.localdate() or not batch.update(discarded_on=date, discarded_grams=grams):
        return HttpResponseBadRequest("Check the date and loose weight, or reload to see if this harvest was closed.")
    return HttpResponseRedirect(reverse("report"))
