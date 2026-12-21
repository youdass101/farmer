from django.db import transaction
from ..models import *
from ..forms import *
from collections import defaultdict
from ..analytics import local_date, today_local


def trayser(type, sdata="all"):
    if sdata=="all":
        sdata = Tray.objects.all()
    # GET TODAYS DATE 
    cd = str(datetime.date(datetime.today()))

    data = [row.serialize() for row in sdata.filter(wasted_on__isnull=True, wasted_in__isnull=True)]
    if type == "active":
        # GET ONLY ACTIVE NONE HARVEST TRAYS
        active = [x for x in data if not x["harvest"]]
    else:
        active = [x for x in data if x["harvest"]]
    
    return {"cd": cd, "active": active}


# update update tray
@transaction.atomic
def updateitem (data, dobject, dform, att=1):
    """Validate edits atomically; undoing a batch also releases its waste metadata."""
    type = data["type"] # type of action
    # Serialize single-tray edits and harvests with bulk harvest and waste.
    if dobject == Tray and type != "new":
        if not Tray.objects.select_for_update().filter(pk=data["id"], wasted_on__isnull=True, wasted_in__isnull=True).exists():
            return False
    if dobject == Harvest and type in ("new", "edit"):
        if not Tray.objects.select_for_update().filter(pk=data.get("tray"), wasted_on__isnull=True, wasted_in__isnull=True).exists():
            return False
    if type != "new":
        item = dobject.objects.get(id=data["id"]) # Tray object

    if type == "loadedit": # load edit form
        if dform == Dnewtray:
            initial = {'count':att} # trays qtt
            form = dform(instance=item, count=att, initial=initial)
        else:
            form = dform(instance=item)

        list = dobject.objects.all() # all trays 
        return {"editform": form, "form": dform(), "data": list}
    
    if type == "delete": # delete tray
        if dobject == BulkHarvest:
            item.wasted_trays.update(waste_reason=Tray.WasteReason.UNKNOWN, waste_notes="")
        item.delete()
        return True

    if type == "edit": # edit tray
        nitem = dform(data, instance=item)

    if type == "new": # create new tray
        nitem = dform(data)

    if nitem.is_valid(): # check if form is valid
        nitem.save()
        return True

    else:
        return False



def collectanalyticdata(object):
    """Present one grouped active batch using prefetched crop settings."""
    today = today_local()
    started = local_date(object['start'])
    return {
        'name': object['name__name'],
        'start': started,
        'quantity': object['qtt'], 
        'end': started + timedelta(object['name__harvest']),
        'days': today - started,
        'seeds': object['seeds'], 
        'soil': object['soil'],
        'listid': object['list_id'],
        'today': str(today)
    }

def groupingtrays ():
    """Group compatible active trays with two queries, without per-crop lookups."""
    # filter only non harvested trays
    active = Tray.objects.filter(wasted_on__isnull=True, wasted_in__isnull=True).exclude(id__in=Harvest.objects.values('tray'))
    # group trays by name and date
    grouped = active.values('name', 'name__name', 'name__harvest', 'medium_id', 'start').annotate(
        qtt=models.Count('name'),
        seeds=models.Sum('seeds_weight'),
        soil=models.Sum('medium_weight'),
    )
    identifiers = defaultdict(list)
    for pk, plant, started, medium in active.order_by('pk').values_list('pk', 'name_id', 'start', 'medium_id'):
        identifiers[(plant, started, medium)].append(pk)
    return [collectanalyticdata({**row, 'list_id': identifiers[(row['name'], row['start'], row['medium_id'])]})
            for row in grouped.order_by('-start', 'name', 'medium_id')]

def filter_data(ob, data):
    if data["search"] != "":
        if ob == Tray:
            sdata = ob.objects.filter(fname__contains=data["search"])
        else:
            sdata = ob.objects.filter(name__contains=data["search"])
    else:
        sdata = ob.objects.all().order_by(data["filter"])   
    return sdata 

def filter_tray(ob, data, state):
    filter_name = data["filter"]
    if data["search"] or filter_name not in {"days", "end"}:
        return trayser(state, filter_data(ob, data))

    serialized = [row.serialize() for row in Tray.objects.filter(wasted_on__isnull=True, wasted_in__isnull=True)]
    sorted_data = sorted(serialized, key=lambda row: row[filter_name])
    if state == "active":
        active = [row for row in sorted_data if not row["harvest"]]
    else:
        active = [row for row in sorted_data if row["harvest"]]
    return {"cd": str(datetime.date(datetime.today())), "active": active}
