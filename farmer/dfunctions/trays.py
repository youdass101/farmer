"""Atomic tray creation and edits scoped to the batch selected by the user."""
import hashlib
import json

from django.core import signing
from django.db import transaction

from ..forms import Dnewtray
from ..models import Tray, TrayCreationRequest
from .bulkharvest import parse_tray_ids

SELECTION_SALT = "farmer.tray-batch"


class TrayValidationError(Exception):
    def __init__(self, form, message=None):
        if message:
            form.add_error(None, message)
        self.form = form
        super().__init__(message or "Invalid tray submission.")


def create_trays(data, user):
    """Take tray-form POST data and its owner; create one batch or reject it.

    Dnewtray validates the fields; TrayCreationRequest identifies retries by
    submission id, owner and payload. Tray.save allocates each persistent number.
    Returns None for success/already completed retries; raises TrayValidationError
    for invalid/conflicting input. All new trays and retry metadata commit together.
    Used by both index and traylist creation views, independently of analytics.
    """
    form = Dnewtray(data)
    if not form.is_valid():
        raise TrayValidationError(form)
    values = form.cleaned_data
    payload = {key: str(values[key]) for key in ("start", "count", "seeds_weight", "medium_weight")}
    payload.update(name=values["name"].pk, medium=values["medium"].pk)
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    with transaction.atomic():
        submission, created = TrayCreationRequest.objects.get_or_create(
            pk=values["submission_id"], defaults={"user": user, "payload_hash": digest},
        )
        if not created:
            if submission.user_id != user.pk or submission.payload_hash != digest:
                raise TrayValidationError(form, "This submission was already used. Reload the page before creating another batch.")
            return
        # Tray.save allocates numbers under the product lock for every write path.
        for _ in range(values["count"]):
            Tray.objects.create(
                name=values["name"], medium=values["medium"], start=values["start"],
                seeds_weight=values["seeds_weight"],
                medium_weight=values["medium_weight"],
            )


def load_batch_form(raw_ids):
    ids = parse_tray_ids(raw_ids)
    trays = {tray.pk: tray for tray in Tray.objects.filter(pk__in=ids)}
    if len(trays) != len(ids) or Tray.objects.filter(pk__in=ids).exclude(harvest__isnull=True, wasted_on__isnull=True, wasted_in__isnull=True).exists():
        raise ValueError("The selected batch changed. Reload the page.")
    return Dnewtray(instance=trays[ids[0]], count=len(ids), initial={
        "count": len(ids), "batch_selection": signing.dumps(ids, salt=SELECTION_SALT),
    })


def edit_batch(data):
    error_form = Dnewtray(data, instance=Tray())
    try:
        ids = signing.loads(data.get("batch_selection", ""), salt=SELECTION_SALT)
        ids = parse_tray_ids(str(ids))
        count = int(data.get("count", ""))
        if count < 1 or count > len(ids) or int(data.get("id", "")) != ids[0]:
            raise ValueError
    except (signing.BadSignature, ValueError, TypeError):
        raise TrayValidationError(error_form, "Invalid batch selection. Reload the page.")
    with transaction.atomic():
        selected_ids = ids[:count]
        trays = {tray.pk: tray for tray in Tray.objects.select_for_update().filter(pk__in=selected_ids).order_by("pk")}
        if len(trays) != count or Tray.objects.filter(pk__in=selected_ids).exclude(harvest__isnull=True, wasted_on__isnull=True, wasted_in__isnull=True).exists():
            raise TrayValidationError(error_form, "The selected batch changed or was harvested. Reload the page.")
        if data.get("type") == "delete":
            Tray.objects.filter(pk__in=selected_ids).delete()
            return
        if data.get("type") != "edit":
            raise TrayValidationError(error_form, "Unsupported batch action.")
        forms = [Dnewtray(data, instance=trays[pk]) for pk in selected_ids]
        for form in forms:
            if not form.is_valid():
                raise TrayValidationError(form)
        # Tray.save preserves numbers for ordinary edits and allocates on product changes.
        for form in forms:
            form.save()
