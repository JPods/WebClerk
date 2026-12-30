"""A journalized document is reversed: never deleted, voided or canceled. One that is not journalized may end, and gives back what it did.

Bill, Q834 (2026-12-29): "I do not think we should allow a posted receipt or the workorder for that receipt to be
deleted, voided or canceled. They must be reversed." Q849 (2026-12-29): "yes, a journalized invoice cannot be voided, canceled, or
deleted." And the line between the two (2026-12-29): "The line is drawn that journalized transactions must be reversed and cannot be
canceled. Unjournalized transations can be canceled, returning acted on items back to their original inventory and other transaction states."

This is the one rule for which documents may end; services/ended.py is what happens when one does. ``standing`` says why one may not:

    an invoice, receipt, workorder or cash that is journalized
    a purchase, or a workorder, with goods in on a receipt that is journalized, or that is not: that receipt ends first, by the same
        rule, and the refusal names it. Canceling the purchase does not cancel it: the receipt is a record of its own, and a
        person looks at the goods before they leave stock
    an order with an invoice that has not ended (Bill, 2026-11-30: the invoices end first)

What may not be said of one is validate_status.NEGATING, the words that say it did not happen. Closed, complete or
archived (COMPLETING) says it finished, and is allowed: it still stands. Every way in asks: the model's save and delete (ended.py,
models/hard_delete), so an admin page, an import and a service are asked as the save door is.

Kept apart from that, because these acts give nothing back: a document with its goods in, or journalized, is not made inactive, which
would hide it (refuse_hidden); it keeps the parent it names, which is how its workorder is known to have goods in (refuse_moved); and
a purchase line whose goods came in is not deleted, cut or changed to another item (refuse_line). An invoice or a receipt that has ended
takes nothing more (refuse_ended). The balance checker lists the documents that ended journalized before the rule (ended_but_standing).

How each is reversed: an invoice by a credit memo, an invoice with negative lines; a receipt by unjournalizing it, with a reason, after
which it is canceled as any other; a workorder's stock and values by an inventory adjustment (Bill, Q847); a payment by unapplying it,
and by a refund when the money goes back.
"""
from __future__ import annotations

from typing import Dict, Optional, Tuple

from django.db.models import Q

from apps.core.services.door import Refused
from apps.transactions.services.validate_status import NEGATING, _without, own_word, word

KINDS = ('receipt', 'purchase', 'workorder', 'invoice', 'cash', 'order')
ACT = {'void': 'voided', 'canceled': 'canceled', 'delete': 'deleted'}
_UNJOURNALIZE = 'unjournalize it, with a reason (accounting or an admin). After that it can be voided, canceled or deleted'


def _active(quantity) -> float:
    return float((quantity if isinstance(quantity, dict) else {}).get('active') or 0)


def _held(document) -> Dict[int, float]:
    """What each stored line of a receipt holds received, or of an invoice holds invoiced, those that hold something."""
    held = document.lines.values_list('pk', 'quantity') if document.pk else ()
    return {pk: _active(quantity) for pk, quantity in held if _active(quantity)}


def _held_for(document) -> Dict[int, int]:
    """The purchase line (of an invoice, the order or quote line) each stored line is for, those that are for one."""
    return dict(document.lines.filter(parent_line_id__isnull=False).values_list('pk', 'parent_line_id')) if document.pk else {}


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
    """Its own work moved stock, and was not undone."""
    from apps.products.models.inventory_layer import InventoryMovement
    if not workorder.pk:
        return False
    return (any(round(sum(float((e or {}).get('qty') or 0) for e in events or []), 6) for events in workorder.lines.values_list('events', flat=True))
            or InventoryMovement.objects.filter(parent_model='workorder', parent_id=workorder.pk).exists())


def by_card(cash) -> bool:
    """A card processor took this payment through WebClerk. The one test of it for a message."""
    return bool(cash.gateway) and cash.gateway != 'manual'


def settled_by_hand(cash) -> bool:
    """A card payment that holds its money and has no token of the processor's: a person settled its charge (Workflow,
    Settle charge) when the processor had given none. Refund card sends money back by the processor's own token for a
    charge WebClerk made; the reference a person typed is the Cash's reference_number, and no refund is ever sent by
    it (Bill, Q866; scrub-gateway S4)."""
    return by_card(cash) and not cash.gateway_transaction_id and cash.holds_money


#: How the money of a card payment goes back when WebClerk holds no charge of its own to refund.
AT_THE_PROCESSOR = ('refund it at the card processor, then record a reversing cash: a new cash for the same amount the '
                    'other way (Enter Cash)')
#: Where the reference of a payment taken outside WebClerk goes.
OUTSIDE_REFERENCE = 'reference_number'


def _name(document) -> str:
    return f'{document._meta.model_name.capitalize()} {document.ida or document.pk}'


def _posted(document) -> Optional[str]:
    """How a journalized document is reversed, in words; None for one that is not journalized."""
    if not getattr(document, 'dt_journaled', 0):
        return None
    kind = document._meta.model_name
    if kind == 'receipt' and document.source_type == document.SOURCE_SMALL_STING:
        return f'{_name(document)} is what a Small-Sting owes. Reject the sting on its review: that reverses it.'
    if kind == 'workorder':
        return (f'{_name(document)} is journalized, so it stays as the record of what was done. To correct its stock and '
                f'values, make an inventory adjustment (a count workorder).')
    total = float((document.totals or {}).get('total') or 0) if kind != 'cash' else float(document.amount or 0)
    is_so = f'{_name(document)} for {total:.2f} is journalized, so it is reversed, not ended. To reverse it: '
    if kind == 'invoice':
        memo = ('an invoice for the same quantities' if total < 0 else
                'a credit memo (open the invoice and choose Workflow, Credit Memo: the same lines at negative quantities, at '
                'the prices it charged)')
        return f'{is_so}make {memo}, and journalize that. If it was journalized by mistake: {_UNJOURNALIZE}.'
    if kind == 'cash':
        # Refund card is offered for a card payment only; a check or cash is given back by a cash the other way.
        back = (f'{AT_THE_PROCESSOR}. Its charge was settled by hand, so Refund card has nothing to send' if settled_by_hand(document) else
                'refund it (Workflow, Refund card)' if by_card(document) else
                'record a reversing cash: a new cash for the same amount the other way (Enter Cash)')
        return (f'{is_so}take it off what it paid (Unapply), and if the money goes back, {back}. If it was journalized by '
                f'mistake: {_UNJOURNALIZE}.')
    return f'{is_so}{_UNJOURNALIZE}, and what it did goes back: its goods out of stock, and nothing owed for them.'


def how_reversed(document) -> Optional[str]:
    """The words above for another refusal of the same document (models/hard_delete.py: its delete, and its lines)."""
    return _posted(document)


def _goods_in(document) -> list:
    """The receipts made for a purchase or a workorder that are journalized or hold goods."""
    return [r for r in _receipts_for(document) if r.dt_journaled or _held(r)] if document._meta.model_name in ('purchase', 'workorder') else []


def _standing(document) -> Optional[Tuple[str, str]]:
    """(code, why) this document may not end; None when it may."""
    why = _posted(document)
    if why:
        return 'must_be_reversed', why
    kind, receipts = document._meta.model_name, _goods_in(document)
    if receipts:
        named = ', '.join(r.ida or f'#{r.pk}' for r in receipts)
        first = next((r for r in receipts if r.dt_journaled), None)
        how = _posted(first) if first else 'Cancel that receipt, or delete it: its goods leave stock, and nothing is owed for them.'
        return ('must_be_reversed' if first else 'receipts_first',
                f'{_name(document)} has goods received for it on receipt {named}, and that comes first. {how} Then the {kind} can be ended.'
                + (' If only part of it came and no more will, close the purchase as complete instead.' if kind == 'purchase' else ''))
    if kind == 'order':
        why = _invoiced(document)
        return ('order_has_invoices', why) if why else None
    return None


def live_invoices(order) -> list:
    """The order's invoices that still count: the one rule for "an order with invoices", asked by cancel (a save of the status,
    order~close) and by delete (fulfillment/packages.py). Which invoices are the order's is order_invoices.invoices_of: by parent, by
    line and by package. One that ended and is not journalized is worth nothing (ended.py) and keeps the order from neither (Bill,
    2026-12-29: "if users want to delete a canceled document they can")."""
    from apps.transactions.services.order_invoices import invoices_of
    if not order.pk:
        return []
    return list(invoices_of(order.pk).filter(_without(NEGATING) | Q(dt_journaled__gt=0)).order_by('pk'))


def _invoiced(order) -> str:
    """Bill, 2026-11-30: canceling an order "can only be done if there are no journalized invoices for that order. In which case the
    invoices would have to first be canceled, then the order." Names only the invoices the person could read; the count is the order's."""
    from apps.core.services.door import acting_actor
    live = live_invoices(order)
    if not live:
        return ''
    actor, readable = acting_actor(), set()
    if actor is not None:
        from apps.core.services.record_serialize import visible_queryset
        readable = set(visible_queryset('invoice', actor=actor)[1].filter(pk__in=[i.pk for i in live]).values_list('pk', flat=True))
    named = ', '.join(i.ida or f'#{i.pk}' for i in live[:8] if i.pk in readable)
    posted = sum(bool(i.dt_journaled) for i in live)
    how = (f' {posted} of them are journalized: unjournalize each, then void it.' if posted else ' Void each invoice first.')
    return (f'This order has {len(live)} invoice(s){f" ({named})" if named else ""}, so it cannot be canceled.{how} '
            'To end an order that was partly invoiced, open the order and choose Workflow, Complete.')


def standing(document) -> Optional[str]:
    """Why this document may not end, and what to do, in words; None when it may."""
    found = _standing(document)
    return found[1] if found else None


def _acted(document) -> Optional[str]:
    """Why this document may not be hidden or moved: ``standing``, or its goods are in."""
    why = standing(document)
    if why:
        return why
    if document._meta.model_name == 'receipt' and _held(document):
        return f'{_name(document)} has its goods in stock. If they did not come, cancel it or delete it: they go back out, and nothing is owed.'
    if document._meta.model_name == 'workorder' and _moved_stock(document):
        return f'{_name(document)} has moved stock. If the work was not done, cancel it or delete it: what it moved goes back.'
    return None


def refuse(document, status: str) -> None:
    """Refuse to end a document that stands."""
    found = _standing(document)
    if found:
        code, why = found
        raise Refused(409, code, f'Not {ACT.get(status) or f"set to {status}"}. {why}', {'status': status})


def before(ctx) -> None:
    """What the lines of a receipt or an invoice hold before this save touches them, for refuse_ended and refuse_ended_source, and
    which lines they are for (refuse_moved)."""
    ctx.held_before, ctx.held_for = _held(ctx.obj), _held_for(ctx.obj)


def refuse_hidden(ctx) -> None:
    """One that stands stays active: made inactive it leaves the lists and answers no command, with its goods still in."""
    if ctx.obj.is_active or (ctx.is_update and not ctx.was.get('is_active', True)):
        return
    why = _acted(ctx.obj)
    if why:
        raise Refused(409, 'must_be_reversed', f'Not made inactive. {why}', {'is_active': False})


def refuse_ended(ctx) -> None:
    """After the lines are stored: a receipt that has ended receives nothing, and an invoice that has ended bills nothing. One that ended
    with its goods in before this rule can still be saved, and its goods taken out."""
    status, kind = word(ctx.obj.status), ctx.obj._meta.model_name
    if status not in NEGATING or not any(abs(now) > abs(ctx.held_before.get(pk, 0)) for pk, now in _held(ctx.obj).items()):
        return
    if kind == 'invoice':
        raise Refused(409, 'invoice_ended', f'Nothing was added: {_name(ctx.obj)} is {status}, so it is worth nothing. Set its status back '
                                            f'to released first, or make a new invoice.', {'status': status})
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
    more = any(abs(now) > abs(ctx.held_before.get(pk, 0)) for pk, now in _held(receipt).items())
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


def refuse_moved(ctx) -> None:
    """A purchase or receipt that stands keeps the parent it names: that is how its workorder is known to have goods in. A journalized
    invoice keeps its own too: moved, its order would have the quantity to bill again."""
    kind = ctx.obj._meta.model_name
    if kind == 'invoice' and not ctx.obj.dt_journaled:
        return                      # until it is journalized, which order it is for may be corrected
    if ctx.is_update and kind in ('receipt', 'invoice'):
        held, now = _held(ctx.obj), _held_for(ctx.obj)
        for pk, was in ctx.held_for.items():
            if pk in held and now.get(pk) != was:
                raise Refused(409, 'must_be_reversed', f'Not moved: line {pk} stays on {"purchase line" if kind == "receipt" else "line"} {was}, which it '
                              f'{"received" if kind == "receipt" else "billed"}. '
                              f'{_acted(ctx.obj)}', {'line_id': pk, 'parent_line_id': was})
    was = (ctx.was.get('parent_model'), ctx.was.get('parent_id'))
    if ctx.is_update and all(was) and was != (ctx.obj.parent_model, ctx.obj.parent_id):
        why = _acted(ctx.obj)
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
                  f'receipt {named}' + (f', and {now["active"]:g} is less' if same_item else '') + f'. That comes first: {_acted(lines[0].receipt)}',
                  {'line_id': line.pk, 'received': received})


def ended_but_standing() -> list:
    """The documents that have ended and are journalized, or have goods in on a receipt, or were made inactive so. A rejected
    Small-Sting is not one: its rejection reversed it. One that ended and never gave back what it did is ended.still_counted's."""
    from apps.transactions.models import Cash, Invoice, Purchase, Receipt, WorkOrder
    out = []
    for model in (Receipt, Purchase, WorkOrder, Invoice, Cash):
        rows = model.objects.filter(~_without(NEGATING) if model is Cash else ~_without(NEGATING) | Q(is_active=False)).order_by('pk')
        if model is Receipt:
            rows = rows.exclude(source_type=Receipt.SOURCE_SMALL_STING)
        out += [(row, why) for row in rows if (why := (standing if word(row.status) in NEGATING else _acted)(row))]
    return out
