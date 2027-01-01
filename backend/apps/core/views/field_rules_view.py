"""Field rules for one model, optionally for one record.

GET /wcapi/<model_name>/fields/?id=<pk>

Returns what this user may see and change, by role (the model's wc:model Setting), and —
when an id is given — what the record's own state locks:

    {"view": [...], "edit": [...], "locked": [...], "journalized": bool, "json_objects": [...],
     "journal_blocks": [{status, why, to_post}], "journal_held": "<status>"}

``journal_blocks`` are the statuses that keep this kind of document out of the GL
(transactions/services/journal_blocks.py), [] for a model that is not journalized; ``journal_held`` is
the one that holds this record, or ''.

``json_objects`` is every JSON object the model has that this user may see any part of, in the
model's own order: what a form's json panel lists (Bill, 2026-11-12: list all objects in the
panel rather than fold them into metadata, prefs or refs). A layout orders or hides them; a new
object shows on every form without a layout change.

What a journalized document locks is transactions/models/journal_lock.py's to say. Cash,
comments and operational fields stay editable (Bill, 2026-09-17). The UI shows a
field that is viewable but not editable with an italic label.
"""
from __future__ import annotations
from apps.core.services.door import Actor

from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from common.api_responses import api_response



def locked_fields_for(record) -> list:
    """The fields this record's own state locks. Empty when nothing is locked. A journalized Cash
    locks all but a few of its fields, which its own rule says (CashBehaviour.AFTER_JOURNAL). A
    contact's customer, vendor, manufacturer or rep, once set, is moved only by contact~delink
    (ContactBehaviour.before_save refuses it)."""
    from apps.core.models import Contact
    from apps.orgs.services.contact_linking import CONTACT_ROLES
    from apps.transactions.behaviours import CashBehaviour
    from apps.transactions.models import Cash, journal_lock
    from apps.transactions.models.base_line_model import BaseLineCore
    if record is None:
        return []
    if isinstance(record, Contact):
        return [role for role in CONTACT_ROLES if getattr(record, f'{role}_id')]
    if isinstance(record, BaseLineCore):
        header = record.parent
        return journal_lock.locked_on(type(record), journal_lock.LINE) if getattr(header, 'dt_journaled', 0) else []
    if not getattr(record, 'dt_journaled', 0):
        return []
    if isinstance(record, Cash):
        return [f.name for f in Cash._meta.concrete_fields if f.name not in CashBehaviour.AFTER_JOURNAL]
    return journal_lock.locked_on(type(record), journal_lock.DOCUMENT)


#: The envelopes every record has. On a form they come after the model's own JSON objects
#: (Bill, 2026-11-26: "canonical fields and model specific jsons should be at the top of the form
#: with .refs, .prefs, metadata and config below").
ENVELOPES_LAST = ('refs', 'prefs', 'metadata', 'config')


def json_objects_for(model, view_fields) -> list:
    """The model's JSON columns of which the viewer may see at least one leaf: the model's own
    (cost, quantity, totals, ...) first, in model order, then the envelopes every record has."""
    from django.db import models as dj
    seen = {str(path).split('.')[0] for path in view_fields}
    names = [f.name for f in model._meta.concrete_fields
             if isinstance(f, dj.JSONField) and f.name in seen]
    return ([n for n in names if n not in ENVELOPES_LAST]
            + [n for n in ENVELOPES_LAST if n in names])


class FieldRulesView(APIView):
    """What this user may see and change on a model, and what the record locks.

    Reports the rules the API enforces: the role's positive lists in the model's
    wc:model Setting (apps/core/services/access.py).
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, model_name: str):
        from apps.core.services.role_filter import get_allowed_fields
        from apps.core.utils import registry

        model = registry.resolve(model_name)
        if model is None:
            return api_response(success=False, status_code=400,
                                message=f"unknown model: {model_name}",
                                error={"code": "unknown_model"})

        user = request.user
        actor = Actor.from_request(request)
        view_fields = get_allowed_fields(actor, model_name, mode="view")
        edit_fields = get_allowed_fields(actor, model_name, mode="edit")

        record = None
        record_id = request.query_params.get('id')
        if record_id:
            record = model._default_manager.filter(pk=record_id).first()
            if record is None:
                return api_response(success=False, status_code=404,
                                    message=f"{model_name} {record_id} not found",
                                    error={"code": "not_found"})

        locked = locked_fields_for(record)
        if locked:
            edit_fields = [f for f in edit_fields if f.split('.')[0] not in locked]
            denied_edit = locked
        else:
            denied_edit = []

        from apps.transactions.services import journal_blocks
        kind = model._meta.model_name
        return api_response(data={
            'model_name': model_name,
            'journal_blocks': journal_blocks.for_kind(kind),
            'journal_held': journal_blocks.blocked_by(record, kind) if record is not None else '',
            'id': record.pk if record is not None else None,
            'view': view_fields,
            'edit': edit_fields,
            'edit_deny': denied_edit,
            'locked': locked,
            'journalized': bool(record is not None and getattr(record, 'dt_journaled', 0)),
            'json_objects': json_objects_for(model, view_fields),
            'source': 'rbac',
        })
