"""A receipt whose goods came in, and the workorder for it, are reversed: never deleted, voided or canceled.

Bill, Q834 (2026-12-29): "I do not think we should allow a posted receipt or the workorder for that receipt to be
deleted, voided or canceled. They must be reversed."

A receipt stands while it is journalized or a line of it holds a received quantity. A workorder stands while it is
journalized, while its own work has moved stock (what it makes is received on the workorder itself, there is no receipt
for it), or while a receipt made for it stands: one received against the workorder, or against a purchase made from it.

The save door asks refuse_status (behaviours), workorder~close asks refuse, and the delete guard asks standing
(models/hard_delete). The balance checker lists the documents that ended this way before the rule (ended_but_standing).

Reversing a receipt is three acts that exist: unapply what was paid on it, unjournalize it, set received to 0 on its
lines. Then stock, what is owed and the GL are back, and nothing is left standing. A workorder is
reversed by a negative workorder (Bill, Q840; services/workorder_bom.py).
"""
from __future__ import annotations

from typing import Iterable, List, Optional

from django.db.models import Q

from apps.core.services.door import Refused
from apps.transactions.services.validate_status import GONE

KINDS = ('receipt', 'workorder')
_ACT = {'void': 'voided', 'canceled': 'canceled', 'delete': 'deleted'}


def _active(quantity) -> float:
    return float((quantity if isinstance(quantity, dict) else {}).get('active') or 0)


def _received(receipt, lines: Iterable = ()) -> bool:
    """Whether a line holds a received quantity, once ``lines`` (the lines the same save carries) are saved."""
    from apps.transactions.models import ReceiptLine
    held = {str(pk): _active(q) for pk, q in
            ReceiptLine.objects.filter(receipt_id=receipt.pk).values_list('pk', 'quantity')} if receipt.pk else {}
    for i, line in enumerate(l for l in lines or () if isinstance(l, dict)):
        if isinstance(line.get('quantity'), dict) and 'active' in line['quantity']:
            held[str(line.get('id') or f'new-{i}')] = _active(line['quantity'])
    return any(held.values())


def _receipts_for(workorder) -> list:
    """The receipts made for a workorder: against it, or against a purchase made from it."""
    from apps.transactions.models import Purchase, Receipt
    if not workorder.pk:
        return []
    bought = Purchase.objects.filter(parent_model='workorder', parent_id=workorder.pk).values('pk')
    return list(Receipt.objects.filter(Q(parent_model='workorder', parent_id=workorder.pk)
                                       | Q(parent_model='purchase', parent_id__in=bought)).order_by('pk'))


def _moved_stock(workorder) -> bool:
    from apps.products.models.inventory_layer import InventoryMovement
    if not workorder.pk:
        return False
    return (any(isinstance(e, dict) for events in workorder.lines.values_list('events', flat=True) for e in events or [])
            or InventoryMovement.objects.filter(parent_model='workorder', parent_id=workorder.pk).exists())


def _name(document) -> str:
    return f'{document._meta.model_name.capitalize()} {document.ida or document.pk}'


def standing(document, lines: Iterable = ()) -> Optional[str]:
    """Why this receipt or workorder must be reversed, and how, in words; None when nothing of it stands."""
    kind = document._meta.model_name
    posted = bool(getattr(document, 'dt_journaled', 0))
    if kind == 'receipt':
        received = _received(document, lines)
        if not (posted or received):
            return None
        if document.source_type == document.SOURCE_SMALL_STING:
            return f'{_name(document)} is what a Small-Sting owes. Reject the sting on its review: that reverses it.'
        steps: List[str] = []
        if float((document.totals or {}).get('paid') or 0):
            steps.append('take the payment off it (unapply)')
        if posted:
            steps.append('unjournalize it, with a reason (accounting or an admin)')
        if received:
            steps.append('set received to 0 on each line and save, which takes the goods out of stock and what is owed '
                         'off the vendor. Goods that already left the shelf are corrected with a count workorder')
        why = ' and '.join(w for w, is_so in (('is journalized', posted), ('its goods are in stock', received)) if is_so)
        return (f"{_name(document)} {'' if posted else 'was received: '}{why}, so it is reversed, not ended. To reverse it: "
                f"{'; then '.join(steps)}. After that it can be canceled or deleted.")
    receipts = [r for r in _receipts_for(document) if standing(r)]
    if posted or _moved_stock(document):
        why = 'is journalized' if posted else 'has moved stock'
        how = ('save a count workorder (Adjust Inventory) with an adjust line for each item that went in or out, and its '
               'reason.' if document.is_count else
               'make a negative workorder, as a credit memo reverses an invoice: a new workorder that names this one as '
               f'its parent (parent_model workorder, parent_id {document.pk}), with a build line of the quantity to take '
               'back as a negative. Expand it, complete it and journalize it.')
        return f'{_name(document)} {why}, so it stays as the record of what was done. To reverse it, {how}'
    if receipts:
        named = ', '.join(r.ida or f'#{r.pk}' for r in receipts)
        return (f'{_name(document)} has goods received for it on receipt {named}. Reverse that first: {standing(receipts[0])} '
                f'Then the workorder can be ended.')
    return None


def refuse(document, status: str, lines: Iterable = ()) -> None:
    """Refuse to end a receipt or workorder that stands."""
    why = standing(document, lines)
    if why:
        raise Refused(409, 'must_be_reversed', f'Not {_ACT[status]}. {why}', {'status': status})


def refuse_status(ctx) -> None:
    """A save that sets the status to void, canceled or delete, on a receipt or a workorder."""
    status = str(ctx.obj.status or '').strip().lower()
    if status in GONE and ('status' in ctx.changed or not ctx.is_update):
        refuse(ctx.obj, status, ctx.data.get('lines') or ())


def ended_but_standing() -> list:
    """The receipts and workorders at void, canceled or delete that still stand. A rejected Small-Sting is not one: its
    rejection reversed it."""
    from apps.transactions.models import Receipt, WorkOrder
    gone = Q(status__iregex=r'^\s*(' + '|'.join(GONE) + r')\s*$')
    rows = [*Receipt.objects.filter(gone).exclude(source_type=Receipt.SOURCE_SMALL_STING).order_by('pk'),
            *WorkOrder.objects.filter(gone).order_by('pk')]
    return [(row, why) for row in rows if (why := standing(row))]
