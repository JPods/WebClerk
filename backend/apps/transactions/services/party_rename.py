"""A customer or vendor is renamed: its unposted documents take the new name, and a posted one keeps the
name it was posted with (Bill, 2026-12-28, Q798: "unposted yes. posted keep the name when posted.").

The name is on a document twice: ``company``, who it is with, and the bill-to and ship-to blocks. A block
is changed only where it holds the old name: one that names somebody else, a drop shipment, stays.
"""
from __future__ import annotations

import time

from django.apps import apps
from django.db.models import F, Q


def documents_take_the_name(org, was: str) -> int:
    """How many documents took the name. Queryset updates, as every copied value is refreshed: a document's
    own save would judge the whole of it. The version moves on, so a form opened before cannot save it back."""
    changed = 0
    for name in ('Quote', 'Order', 'Invoice', 'Purchase', 'Receipt', 'WorkOrder', 'Cash'):
        Model = apps.get_model('transactions', name)
        fields = {f.name for f in Model._meta.concrete_fields}
        parties = [p for p in ('customer', 'vendor') if p in fields]
        if not parties or 'company' not in fields:
            continue
        theirs = Q()
        for party in parties:
            theirs |= Q(**{f'{party}_id': org.pk})
        rows = Model.objects.filter(theirs, company__id=org.pk).filter(Q(dt_journaled=0) | Q(dt_journaled__isnull=True))
        for doc in rows.iterator():
            values = {'company': {**doc.company, 'name': org.company}}
            held = getattr(doc, 'addresses', None) or {}
            blocks = {role: {**block, 'company': org.company} if isinstance(block, dict) and block.get('company') == was
                      else block for role, block in held.items()}
            if blocks != held:
                values['addresses'] = blocks
            if values['company'] != doc.company or 'addresses' in values:
                Model.objects.filter(pk=doc.pk).update(**values, version=F('version') + 1,
                                                       dt_modified=int(time.time() * 1000))
                changed += 1
    return changed
