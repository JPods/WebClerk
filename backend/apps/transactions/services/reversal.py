"""A receipt whose goods came in, and the purchase and the workorder for it, are reversed: never deleted, voided or canceled.

Bill, Q834 (2026-12-29): "I do not think we should allow a posted receipt or the workorder for that receipt to be
deleted, voided or canceled. They must be reversed."

A receipt stands while it is journalized or a line of it holds a received quantity. A workorder stands while it is
journalized, while its own work has moved stock (what it makes is received on the workorder itself, there is no receipt
for it), or while a receipt made for it stands: one received against the workorder, or against a purchase made from it.
A purchase stands while a receipt made from it does, by the receipt's parent or by its lines: without the purchase nothing
says which workorder the goods were for. For the same reason neither it nor the receipt is moved to another parent then.

What may not be said of one is validate_status.NEGATING, the words that say it did not happen. Closed, complete or
archived (COMPLETING) says it finished, and is allowed: it still stands. The save door asks refuse_ended last, when the lines of the
save are stored, in its transaction (judge_stored), so what is judged is what is stored and never what the payload says of a line;
a refusal takes the whole save back. workorder~close asks refuse, and so does the delete guard (models/hard_delete). A
receipt that has ended receives nothing (refuse_ended) and is not journalized (journal_blocks). The balance checker lists the documents that ended this way before the rule (ended_but_standing). Nor is one that
stands made inactive, which would hide it with its goods in (refuse_hidden).

Reversing a receipt is three acts that exist: unapply what was paid on it, unjournalize it, set received to 0 on its
lines. Then stock, what is owed and the GL are back, and nothing is left standing. A workorder is
reversed by a negative workorder (Bill, Q840; services/workorder_bom.py).
"""
from __future__ import annotations

from typing import Dict, List, Optional

from django.db.models import Q

from apps.core.services.door import Refused
from apps.transactions.services.validate_status import NEGATING, own_word, word

KINDS = ('receipt', 'purchase', 'workorder')
_ACT = {'void': 'voided', 'canceled': 'canceled', 'delete': 'deleted'}


def _active(quantity) -> float:
    return float((quantity if isinstance(quantity, dict) else {}).get('active') or 0)


def _received(receipt) -> Dict[int, float]:
    """What each stored line holds received, those that hold something."""
    from apps.transactions.models import ReceiptLine
    held = ReceiptLine.objects.filter(receipt_id=receipt.pk).values_list('pk', 'quantity') if receipt.pk else ()
    return {pk: _active(quantity) for pk, quantity in held if _active(quantity)}


def _received_for(receipt) -> Dict[int, int]:
    """The purchase line each stored line is for, those that are for one."""
    from apps.transactions.models import ReceiptLine
    return dict(ReceiptLine.objects.filter(receipt_id=receipt.pk, parent_line_id__isnull=False)
                .values_list('pk', 'parent_line_id')) if receipt.pk else {}


def _receipts_for(document) -> list:
    """The receipts made for a purchase, or for a workorder: against it, or against a purchase made from it."""
    from apps.transactions.models import Purchase, PurchaseLine, Receipt, ReceiptLine
    if not document.pk:
        return []
    if document._meta.model_name == 'purchase':
        bought, own = [document.pk], Q()
    else:
        bought = Purchase.objects.filter(parent_model='workorder', parent_id=document.pk).values('pk')
        own = Q(parent_model='workorder', parent_id=document.pk)
    lines = ReceiptLine.objects.filter(parent_line_id__in=PurchaseLine.objects.filter(purchase_id__in=bought).values('pk'))
    return list(Receipt.objects.filter(own | Q(parent_model='purchase', parent_id__in=bought)
                                       | Q(pk__in=lines.values('receipt_id'))).order_by('pk'))


def _moved_stock(workorder) -> bool:
    from apps.products.models.inventory_layer import InventoryMovement
    if not workorder.pk:
        return False
    return (any(isinstance(e, dict) for events in workorder.lines.values_list('events', flat=True) for e in events or [])
            or InventoryMovement.objects.filter(parent_model='workorder', parent_id=workorder.pk).exists())


def _takes_back(workorder) -> bool:
    """A negative workorder: every item it says is made has a − quantity."""
    made = [_active(q) for q, refs in workorder.lines.filter(line_type='build').values_list('quantity', 'refs')
            if not ((refs or {}).get('bom') or {}).get('parent_line_id')]
    return bool(made) and all(q < 0 for q in made)


def _name(document) -> str:
    return f'{document._meta.model_name.capitalize()} {document.ida or document.pk}'


def standing(document) -> Optional[str]:
    """Why this receipt, purchase or workorder must be reversed, and how, in words; None when nothing of it stands."""
    kind = document._meta.model_name
    posted = bool(getattr(document, 'dt_journaled', 0))
    if kind == 'receipt':
        received = _received(document)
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
    if kind == 'workorder' and (posted or _moved_stock(document)):
        why = 'is journalized' if posted else 'has moved stock'
        how = ('save a count workorder (Adjust Inventory) with an adjust line for each item that went in or out, and its '
               'reason.' if document.is_count else
               'make a new workorder that builds again what this one took back: a build line of that quantity as a positive, '
               'and no parent. Expand it, complete it and journalize it. A negative workorder is corrected that way, not by '
               'another negative.' if _takes_back(document) else
               'make a negative workorder, as a credit memo reverses an invoice: a new workorder that names this one as '
               f'its parent (parent_model workorder, parent_id {document.pk}), with a build line of the quantity to take '
               'back as a negative. Expand it, complete it and journalize it.')
        return f'{_name(document)} {why}, so it stays as the record of what was done. To reverse it, {how}'
    if receipts:
        named = ', '.join(r.ida or f'#{r.pk}' for r in receipts)
        return (f'{_name(document)} has goods received for it on receipt {named}. Reverse that first: {standing(receipts[0])} '
                f'Then the {kind} can be ended.')
    return None


def refuse(document, status: str) -> None:
    """Refuse to end a receipt, purchase or workorder that stands."""
    why = standing(document)
    if why:
        raise Refused(409, 'must_be_reversed', f'Not {_ACT.get(status) or f"set to {status}"}. {why}', {'status': status})


def before(ctx) -> None:
    """What a receipt's lines hold before this save touches them, for refuse_ended and refuse_ended_source, and which
    purchase lines they are for (refuse_moved)."""
    ctx.received_before, ctx.received_for = _received(ctx.obj), _received_for(ctx.obj)


def refuse_hidden(ctx) -> None:
    """One that stands stays active: made inactive it leaves the lists and answers no command, with its goods still in."""
    if ctx.obj.is_active or (ctx.is_update and not ctx.was.get('is_active', True)):
        return
    why = standing(ctx.obj)
    if why:
        raise Refused(409, 'must_be_reversed', f'Not made inactive. {why}', {'is_active': False})


def refuse_ended(ctx) -> None:
    """After the lines are stored: a receipt, purchase or workorder that stands is not ended, and a receipt that has ended receives
    nothing. One that ended with its goods in before this rule can still be saved, and its goods taken out."""
    status, kind = word(ctx.obj.status), ctx.obj._meta.model_name
    if status not in NEGATING:
        return
    if not ctx.is_update or word(ctx.was.get('status')) != status:
        refuse(ctx.obj, status)
    elif kind == 'receipt' and any(
            abs(now) > abs(ctx.received_before.get(pk, 0)) for pk, now in _received(ctx.obj).items()):
        raise Refused(409, 'receipt_ended', f'Nothing was received: {_name(ctx.obj)} is {status}. Make a new receipt for '
                                            f'these goods.', {'status': status})


def _sources(receipt) -> list:
    """The purchases and workorders a receipt's goods are for: its parent, the purchases of its lines, and the workorder
    each purchase was made for. Locked, so none of them ends while the goods come in."""
    from apps.transactions.models import Purchase, PurchaseLine, ReceiptLine, WorkOrder
    parent = {receipt.parent_model: receipt.parent_id}
    lines = ReceiptLine.objects.filter(receipt_id=receipt.pk, parent_line_id__isnull=False).values('parent_line_id')
    bought = list(Purchase.objects.select_for_update().filter(
        Q(pk=parent.get('purchase')) | Q(pk__in=PurchaseLine.objects.filter(pk__in=lines).values('purchase_id'))).order_by('pk'))
    made_for = [p.parent_id for p in bought if p.parent_model == 'workorder']
    return [*bought, *WorkOrder.objects.select_for_update().filter(
        pk__in=[pk for pk in (*made_for, parent.get('workorder')) if pk]).order_by('pk')]


def refuse_ended_source(ctx) -> None:
    """Goods are not received for a purchase or workorder that did not happen, and no receipt is made from one."""
    receipt = ctx.obj
    more = any(abs(now) > abs(ctx.received_before.get(pk, 0)) for pk, now in _received(receipt).items())
    renamed = (ctx.was.get('parent_model'), ctx.was.get('parent_id')) != (receipt.parent_model, receipt.parent_id)
    if ctx.is_update and not more and not renamed:
        return
    for source in _sources(receipt):
        status = own_word(source)
        if status in NEGATING:
            kind = source._meta.model_name
            raise Refused(409, 'source_ended', f'Nothing was received: {_name(source)} is {status}, and this receipt is for it. '
                          f'If the goods did come, set the {kind} back to released, then receive them. If they are for '
                          f'something else, receive them on a purchase for that.', {'model': kind, 'id': source.pk, 'status': status})


def _work_done(workorder) -> bool:
    """Journalized, complete, or moved stock. A count that is still open moves as it is counted, and is not done."""
    return bool(workorder.dt_journaled or own_word(workorder) == 'complete'
                or (not workorder.is_count and _moved_stock(workorder)))


def refuse_moved(ctx) -> None:
    """A purchase or receipt that stands keeps the parent it names: that is how its workorder is known to have goods in.
    A workorder that was done keeps the parent it has, or its having none."""
    if ctx.is_update and ctx.obj._meta.model_name == 'receipt':
        held, now = _received(ctx.obj), _received_for(ctx.obj)
        for pk, was in ctx.received_for.items():
            if pk in held and now.get(pk) != was:
                raise Refused(409, 'must_be_reversed', f'Not moved: line {pk} stays on purchase line {was}, which it received. '
                              f'{standing(ctx.obj)}', {'line_id': pk, 'parent_line_id': was})
    was = (ctx.was.get('parent_model'), ctx.was.get('parent_id'))
    if ctx.is_update and ctx.obj._meta.model_name == 'workorder':
        if tuple(v or None for v in was) != (ctx.obj.parent_model or None, ctx.obj.parent_id or None) and _work_done(ctx.obj):
            named = f'{was[0]} {was[1]}' if all(was) else 'no parent'
            raise Refused(409, 'must_be_reversed', f'Not moved: it stays on {named}. {standing(ctx.obj) or ""}'.strip(),
                          {'parent_model': was[0], 'parent_id': was[1]})
        return
    if ctx.is_update and all(was) and was != (ctx.obj.parent_model, ctx.obj.parent_id):
        why = standing(ctx.obj)
        if why:
            raise Refused(409, 'must_be_reversed', f'Not moved: it stays on {was[0]} {was[1]}. {why}',
                          {'parent_model': was[0], 'parent_id': was[1]})


def refuse_line(line, was: Dict, now: Optional[Dict]) -> None:
    """A purchase line whose goods came in is the record of what they were bought as: it is not deleted (``now`` None), its
    item is not changed, and its quantity is not cut below what was received. ``was`` and ``now`` are what the line holds
    (BaseLineCore._held_values). A quantity already below what came in, an over-shipment, is not cut further."""
    from apps.transactions.models import ReceiptLine
    if line.pk is None or not was:
        return
    if now and now['item_id'] == was['item_id'] and abs(now['active']) >= abs(was['active']) and now['active'] * was['active'] >= 0:
        return
    lines = [l for l in ReceiptLine.objects.filter(parent_line_id=line.pk).select_related('receipt').order_by('pk') if _active(l.quantity)]
    received = sum(_active(l.quantity) for l in lines)
    same_item = now and now['item_id'] == was['item_id']
    if not lines or (same_item and received * now['active'] >= 0 and abs(now['active']) >= abs(received)):
        return
    act = ('deleted' if now is None else 'cut' if same_item else 'changed to another item')
    named = ', '.join(dict.fromkeys(l.receipt.ida or f'#{l.receipt_id}' for l in lines))
    raise Refused(409, 'must_be_reversed', f'Not {act}: {received:g} of purchase line {line.line_number or line.pk} came in on '
                  f'receipt {named}' + (f', and {now["active"]:g} is less' if same_item else '') + f'. Reverse that first: {standing(lines[0].receipt)}',
                  {'line_id': line.pk, 'received': received})


def ended_but_standing() -> list:
    """The receipts, purchases and workorders that have ended, or were made inactive, and still stand. A rejected
    Small-Sting is not one: its rejection reversed it."""
    from apps.transactions.models import Purchase, Receipt, WorkOrder
    gone = Q(status__iregex=r'^\s*(' + '|'.join(sorted(NEGATING)) + r')\s*$') | Q(is_active=False)
    rows = [*Receipt.objects.filter(gone).exclude(source_type=Receipt.SOURCE_SMALL_STING).order_by('pk'),
            *Purchase.objects.filter(gone).order_by('pk'), *WorkOrder.objects.filter(gone).order_by('pk')]
    return [(row, why) for row in rows if (why := standing(row))]
