"""A document that ends gives back what it did, and is worth nothing.

Bill, 2026-12-29: "The line is drawn that journalized transactions must be reversed and cannot be canceled. Unjournalized
transations can be canceled, returning acted on items back to their original inventory and other transaction states." And: "if it is
voided, the there is no value. So adding all unpaid invoices values should not include a zero value invoice." And: "Voiding an invoice
should also void its ledger. Same with payments. Ledger has no weight of its own, only as a carrier."

reversal.py says which documents may end. Here one ends: its status moves to one of validate_status.NEGATING, by any door, or it is
deleted. Then, in the same transaction:

    the money applied to an invoice or a receipt goes back to its payment (a reversing Pending each); the payment stays
        whoever ends it: Unapply, the command, is accounting's, and the void asks no role of its own (Bill, Q857, 2026-12-29: "it needs to
        return applied payments back to their records regardless of the role of the person voiding the invoice")
    an invoice's and a receipt's lines give up their quantity: active goes to quantity.cancel, as on an order line completed short. The
        line door writes the Pendings: goods back to the layers they left, received goods off the layer they made, the order or purchase
        line open again. Totals are worked out again to 0, and the ledger is rebuilt from them: no rows
    and their serial numbers with it (line_serials.give_up): an invoice's units are in stock again, a receipt's are no more
    an order, quote, purchase or workorder lets go of what it still commits: its open lines are completed (the same c a person ticks)
    a workorder's own moves are undone, line by line, from the events its Pendings wrote, at the costs they were made at
    a payment comes off what it paid, and holds no money (Cash.holds_money): nothing available, and no ledger row
    the erosion records worked out from its figures are removed (value_erosion.remove_automatic; Bill, Q875): the margin and discount
        an invoice lost, an order's discount, a payment's carrying cost and exchange loss. What a person or an agent recorded stays

No figure asks for a status: there is nothing left to add up. What was entered stays on the document. What cannot go back exactly stops
the whole of it, and the refusal says what is in the way (refuse_what_cannot_go_back).

Set back to a word that does not end it, a document has its quantities again, and its margin and discount erosion records are worked
out again from them (value_erosion.rebuild_automatic). Money is applied again by a person, which brings back a late payment's carrying
cost, and a workorder whose work was undone stays ended. One that ended before this rule changes nothing until a person sets it back and ends it: the balance check
lists it (still_counted).
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from django.db import transaction
from django.db.models import Q
from django.db.models.signals import post_save, pre_save

from apps.core.services.door import Refused
from apps.transactions.services.validate_status import NEGATING, _without, own_word, word

#: Their lines hold what they did: an invoice's shipped, a receipt's received.
MOVES = ('invoice', 'receipt')
#: Their lines commit what is left to do.
COMMITS = ('quote', 'order', 'purchase', 'workorder')
KINDS = (*MOVES, *COMMITS, 'cash')
#: The workorder lines whose moves are undone from their events. An inventory adjustment's are not: it changes costs too.
UNDONE_LINES = ('build', 'consume', 'scrap', 'count', 'adjust')
UNDONE = 'undone'
#: Cash whose money is in doubt or on its way: the command that settles it comes first.
UNSETTLED = {'processing': 'its card is being charged: wait for the answer, or settle it (Workflow, Settle charge)',
             'charge-unknown': 'nobody knows yet whether its card was charged: find out, then Workflow, Settle charge',
             'refund-unknown': 'nobody knows yet whether its refund went through: find out, then Workflow, Settle refund'}


#: Said to a person who typed one of them (CashBehaviour), and by Settle charge on a Cash left at one by hand.
ENTERED_BY_HAND = ('For a payment taken by check, cash, transfer or on another terminal, leave its status as it is: it '
                   'holds its money from the save that enters it.')


def in_doubt(cash) -> bool:
    """A card charge or refund was asked of a processor through WebClerk and its answer is not recorded. One of these
    statuses alone does not say so: before 2026-12-30 a save could write one on a payment no card was charged for
    (browser walk, defect 25), and such a Cash is ended like any other payment that is not journalized."""
    from apps.transactions.services import reversal
    return cash.status in UNSETTLED and (cash.purpose == 'connection-payservice' or reversal.by_card(cash)
                                         or bool(cash.gateway_transaction_id))


def is_ended(document) -> bool:
    return own_word(document) in NEGATING


def ended_out_of_the_gl(model) -> Q:
    """As a filter over one kind of document: those that ended and are not journalized. The one test of it for a list:
    still_counted reads by it, and a report leaves them out by worth_nothing. One that ended journalized, before that was
    refused, keeps its figures: the GL has them."""
    ended = ~_without(NEGATING)
    return ended & Q(dt_journaled=0) if any(f.name == 'dt_journaled' for f in model._meta.concrete_fields) else ended


def worth_nothing(model) -> Q:
    """What a report's figure leaves out, ``.exclude(worth_nothing(Model))``: the documents that ended out of the GL, and
    for a payment one that failed, which holds no money either (Cash.holds_money). Nothing of them is left to add up."""
    return ended_out_of_the_gl(model) | Q(status='failed') if model._meta.model_name == 'cash' else ended_out_of_the_gl(model)


def is_worth_nothing(document, model_name: str) -> bool:
    """An invoice or receipt that has ended and is not in the GL. One that ended journalized, before that was refused, keeps its
    figures: the GL has them."""
    return (model_name in MOVES and not getattr(document, 'dt_journaled', 0) and bool(getattr(document, 'status', ''))
            and is_ended(document))


# ── when ──

def _saves_status(kwargs) -> bool:
    return kwargs.get('update_fields') is None or 'status' in kwargs['update_fields']


def _before_save(sender, instance, **kwargs):
    """One that may not end is refused before its row is written, whatever saves it."""
    from apps.transactions.services import reversal
    if not _saves_status(kwargs):
        return
    stored = sender.objects.filter(pk=instance.pk).first() if instance.pk else None
    instance._was_ended = bool(stored) and is_ended(stored)
    if stored is None or instance._was_ended == is_ended(instance) or getattr(instance, '_reversed', False):
        return
    if is_ended(instance):
        reversal.refuse(stored, word(instance.status))
        refuse_what_cannot_go_back(stored, word(instance.status))
    elif _was_undone(stored):
        raise Refused(409, 'workorder_undone', f'{reversal._name(stored)} was ended and its work was undone, so it stays '
                      f'{own_word(stored)}. Make a new workorder to do the work again.', {'status': instance.status})


def _after_save(sender, instance, created=False, **kwargs):
    if not _saves_status(kwargs):
        return
    from apps.core.services import unit_of_work as uow
    model, pk, was, ends = sender, instance.pk, instance._was_ended, is_ended(instance)
    # An order's added line on one that ended commits nothing either.
    only_release = was and ends and instance._meta.model_name in COMMITS
    if was == ends and not only_release:
        return

    def follow():
        document = model.objects.filter(pk=pk).first()
        if document is None or getattr(document, 'dt_journaled', 0):
            return
        if only_release or (created and ends and document._meta.model_name == 'workorder'):
            _release(document)          # a workorder that came in ended moved nothing here
        elif is_ended(document):
            give_back(document)
        else:
            take_again(document)
        _refresh_org(document)
    # Once the save has stored its lines. A raw save has none to wait for.
    if not uow.defer(('ended', model._meta.model_name, pk), follow):
        follow()


def delete_after_giving_back(document) -> None:
    """Before a document is deleted (hard_delete): it ends first, so its lines hold nothing when they go."""
    from apps.transactions.services import reversal
    from apps.accounts.services.value_erosion import remove_automatic
    if document.pk is None or document._meta.model_name not in KINDS:
        return
    if document._meta.model_name == 'order':
        remove_automatic(document)  # the rest of an order's delete is its own (reversal: one rule for an order with invoices)
        return
    reversal.refuse(document, 'delete')
    if document._meta.model_name in COMMITS and not _acts(document):
        remove_automatic(document)
        return                      # its lines let go of what they commit as they are deleted (line_door)
    refuse_what_cannot_go_back(document, 'delete')
    if document._meta.model_name in MOVES:
        _keep_the_payments(document)
    give_back(document)


def _keep_the_payments(document) -> None:
    """A payment that names this invoice or receipt stays, on the account of the customer or vendor it was for."""
    from apps.transactions.models import Cash
    name, party = document._meta.model_name, 'customer_id' if document._meta.model_name == 'invoice' else 'vendor_id'
    for cash in Cash.objects.select_for_update(of=('self',)).filter(**{f'{name}_id': document.pk}).order_by('pk'):
        fields = [f'{name}_id']
        setattr(cash, f'{name}_id', None)
        if not (cash.customer_id or cash.vendor_id):
            setattr(cash, party, getattr(document, party))
            fields.append(party)
        cash.save(update_fields=[*fields, 'dt_modified', 'version'])


def connect() -> None:
    from django.apps import apps as dj_apps
    for name in ('Invoice', 'Receipt', 'Quote', 'Order', 'Purchase', 'WorkOrder', 'Cash'):
        model = dj_apps.get_model('transactions', name)
        pre_save.connect(_before_save, sender=model, dispatch_uid=f'ended.before.{name}')
        post_save.connect(_after_save, sender=model, dispatch_uid=f'ended.after.{name}')


# ── what is in the way ──

def _stop(document, status: str, why: str, **details):
    from apps.transactions.services import reversal
    raise Refused(409, 'cannot_go_back', f'Not {reversal.ACT.get(status) or f"set to {status}"}, and nothing was changed. '
                                         f'{reversal._name(document)}: {why}', {'status': status, **details})


def refuse_what_cannot_go_back(document, status: str) -> None:
    kind = document._meta.model_name
    if kind == 'cash':
        _cash_that_stays(document, status)
        applications = _applied(cash=document)
    else:
        applications = _applied(target=document) if kind in MOVES else []
        if kind == 'workorder' and _opening(document):
            _stop(document, status, 'it is the record of opening stock. Correct the stock with an inventory adjustment (a count workorder).')
        for line in _lines(document):
            why = _line_that_stays(document, line)
            if why:
                _stop(document, status, f'line {line.line_number or line.pk}, {_item_name(line)}: {why}', line_id=line.pk)
    for application in applications:
        _application_that_stays(document, application, status)
    if kind == 'invoice':
        _charge_in_flight(document, status)
        _label_that_stands(document, status)


def _label_that_stands(invoice, status: str) -> None:
    """A package of the invoice has a carrier label that was bought and still stands: the carrier was paid to move it. Refused
    until the label is voided or removed (Bill, Q872: "reject and coach until the label has been removed or voided"). One marked
    shipped with no label bought is not asked about."""
    from apps.transactions.services import reversal
    from apps.transactions.services.fulfillment import packages
    for package in packages.standing(invoice_id=invoice.pk):
        if packages.label_stands(package):
            label = package.label or {}
            named = ' '.join(str(part) for part in (label.get('carrier') or package.carrier, package.tracking or label.get('tracking')) if part)
            _stop(invoice, status, f'package {package.ida or package.pk} has a carrier label{f" ({named})" if named else ""} that is '
                                   f'{label.get("state")} and still stands, so the carrier is still paid to move it. Void the label '
                                   f'first: {packages.VOID_LABEL}. Then this invoice can be '
                                   f'{reversal.ACT.get(status) or f"set to {status}"}.', package_id=package.pk)


def _opening(workorder) -> bool:
    """Opening stock's movements name the workorder itself, and no line of it says what it moved."""
    from apps.products.models import InventoryMovement
    return InventoryMovement.objects.filter(parent_model='workorder', parent_id=workorder.pk).exists()


def _lines(document) -> list:
    return list(document.lines.order_by('line_number', 'pk')) if document.pk and hasattr(document, 'lines') else []


def _item_name(line) -> str:
    item = line.item if isinstance(line.item, dict) else {}
    return item.get('ida_item') or item.get('description') or f'item {line.item_fk_id or item.get("item_id") or ""}'.strip()


def _number(quantity, key: str = 'active') -> float:
    return float((quantity if isinstance(quantity, dict) else {}).get(key) or 0)


def _used_by_itself(workorder) -> Dict[int, float]:
    """What its own lines took from each layer: a full build uses the parts it made, and they go back first."""
    took: Dict[int, float] = {}
    for line in _lines(workorder):
        for layer_id, held in _on_layers(line).items():
            took[layer_id] = took.get(layer_id, 0.0) + max(held['qty'], 0)
    return took


def _on_layers(line) -> Dict[int, Dict[str, float]]:
    """{layer: {qty, unit_cost}} this line still has out of each layer, from its events: more than 0 it took, less than 0 it put there."""
    net: Dict[int, Dict[str, float]] = {}
    for event in getattr(line, 'events', None) or []:
        for entry in ((event or {}).get('consumed') or {}).get('layers') or []:
            held = net.setdefault(entry['layer_id'], {'qty': 0.0, 'unit_cost': entry.get('unit_cost') or 0})
            held['qty'] = round(held['qty'] + float(entry.get('qty') or 0), 6)
    return {layer_id: held for layer_id, held in net.items() if held['qty']}


def _short(line) -> float:
    """What this line took that the shelf did not have, and has not given back."""
    events = [((event or {}).get('consumed') or {}) for event in getattr(line, 'events', None) or []]
    return round(sum(float(c.get('short') or 0) - float(c.get('short_settled') or 0) for c in events), 6)


def _line_that_stays(document, line) -> str:
    """Why this line's move cannot be taken back exactly, or ''."""
    from apps.core.models.pending import DEFICIT_PURPOSE, Pending
    from apps.products.models import InventoryLayer
    from apps.transactions.services import inventory_adjustment, line_serials
    kind = document._meta.model_name
    if kind in COMMITS and kind != 'workorder':
        return ''
    if kind == 'workorder' and line.line_type not in UNDONE_LINES:
        return ('it is an inventory adjustment that was completed, which may have changed costs. Correct it with another inventory adjustment.'
                if line.events else '')
    put = {}
    if kind == 'receipt':
        moved_on = line_serials.stuck_says(line, 'receipt_line') if _number(line.quantity) > 0 else ''
        if moved_on:
            return moved_on
        restated = inventory_adjustment.gave_new_cost(line) if _number(line.quantity) > 0 else ''
        if restated:
            return restated
        if line.inventory_layer_id and _number(line.quantity) > 0:
            put = {line.inventory_layer_id: _number(line.quantity)}
    else:
        put = {layer_id: -held['qty'] for layer_id, held in _on_layers(line).items() if held['qty'] < 0}
    came, there = sum(put.values()), 0.0
    own = _used_by_itself(document) if kind == 'workorder' and put else {}
    for layer in InventoryLayer.objects.filter(pk__in=put):
        there += max(min(float(layer.remaining_qty()) + own.get(layer.pk, 0), put[layer.pk]), 0)
    if round(came - there, 6) > 0:
        did = {'receipt': 'received', 'invoice': 'returned'}.get(kind, 'made' if line.line_type == 'build' else 'found')
        return (f'{came:g} {did}, {came - there:g} of them have since left (sold, used or scrapped), so only {there:g} can go back. End what '
                f'took them first, or keep this {kind} and correct the stock with an inventory adjustment (a count workorder).')
    short = _short(line)
    if short > 0:
        still = sum(float(p.incremental_remaining('deficit_qty')) for p in Pending.objects.filter(
            purpose=DEFICIT_PURPOSE, dt_processed=0, changes__parent_model=line._meta.model_name, changes__parent_id=line.pk))
        if round(short - still, 6) > 0:
            return (f'{short:g} left before they were in stock, and {short - still:g} of those were made up since by goods received. Those goods '
                    f'are counted against this {kind}. ' + ('Journalize it, then make a credit memo.' if kind == 'invoice' else
                                                            'Correct the stock with an inventory adjustment (a count workorder).'))
    return ''


def _applied(**match) -> list:
    from apps.transactions.services.cash import cash_door
    return [p for p in cash_door._applications(state='applied', **match) if cash_door.live(p)]


def _application_that_stays(document, application, status: str) -> None:
    """An adjustment (a write-off, a discount) or a credit moved between two invoices is not a payment to give back; and a document
    locked by hand is unlocked first (Q820)."""
    from django.apps import apps as dj_apps
    from apps.transactions.models import Cash
    from apps.transactions.services.cash.cash_pending import ADJUSTMENT_METHODS
    from apps.transactions.services.document_lock import lock_of
    said = application.changes or {}
    if document._meta.model_name != 'cash':
        cash = Cash.objects.filter(pk=said.get('cash_id')).first()
        if cash is not None and ((said.get('kind') or '') in ADJUSTMENT_METHODS or not cash.amount):
            _stop(document, status, f'cash {cash.ida or cash.pk} ({cash.method}) of {abs(float(said.get("amount") or 0)):.2f} settles it and is no '
                                    f'payment to give back. Cancel or delete that cash record first.', cash_id=cash.pk)
        return
    for name, key in (('Invoice', 'invoice_id'), ('Receipt', 'receipt_id')):
        paid = dj_apps.get_model('transactions', name).objects.filter(pk=said.get(key) or 0).first()
        if paid is not None and lock_of(paid):
            _stop(document, status, f'it paid {name.lower()} {paid.ida or paid.pk}, which is locked by hand. An admin unlocks that first.')


def _charge_in_flight(invoice, status: str) -> None:
    from apps.transactions.models import Cash
    cash = next((c for c in Cash.objects.filter(invoice_id=invoice.pk, status__in=UNSETTLED).order_by('pk') if in_doubt(c)), None)
    if cash is not None:
        _stop(invoice, status, f'cash {cash.ida or cash.pk} pays it, and {UNSETTLED[cash.status]}.', cash_id=cash.pk)


def _cash_that_stays(cash, status: str) -> None:
    """Card money that moved is not undone by a word."""
    from apps.transactions.services import reversal
    if in_doubt(cash):
        _stop(cash, status, f'{UNSETTLED[cash.status]}.')
    if (cash.metadata or {}).get('refunds'):
        _stop(cash, status, 'part or all of it was refunded, so it stays as the record of that. Refund what is left.')
    if reversal.by_card(cash) and cash.holds_money and cash.amount:
        _stop(cash, status, 'its card was charged. Refund it (Workflow, Refund card): that sends the money back and takes it off what it paid.'
              if not reversal.settled_by_hand(cash) else
              f'its card was charged, and the charge was settled by hand. To send the money back, {reversal.AT_THE_PROCESSOR}.')
    if cash.reconciled:
        _stop(cash, status, 'it is reconciled: the bank has it. Take it off the reconciliation first.')


# ── giving back ──

def _acts(workorder) -> bool:
    return any(line.events for line in _lines(workorder)) if workorder._meta.model_name == 'workorder' else False


def _was_undone(document) -> bool:
    return document._meta.model_name == 'workorder' and any(
        (e or {}).get('kind') == UNDONE for line in _lines(document) for e in line.events or [])


@transaction.atomic
def give_back(document) -> None:
    from apps.transactions.services import line_serials
    from apps.transactions.services.cash import cash_door
    from apps.transactions.services.cash.cash_pending import refresh_cash_available
    kind = document._meta.model_name
    reason = f'{kind} {document.ida or document.pk} {own_word(document) if is_ended(document) else "deleted"}'
    if kind == 'cash':
        cash_door._unwind(cash=document, reason=reason)
        refresh_cash_available(document)
    elif kind in MOVES:
        cash_door._unwind(target=document, reason=reason)
        cash_door._refresh_after(target=document)
        for line in _lines(document):
            held = _number(line.quantity)
            if held and not _still_to_land(document, line):
                line_serials.give_up(line, f'{kind}_line')      # its serial numbers go with its quantity (Q860)
                line.quantity = {**line.quantity, 'active': 0, 'cancel': held}
                line.save()
        _settle_figures(document)
    else:
        _release(document)
        if kind == 'workorder':
            _undo_work(document, reason)
    # What it lost is gone with what it was worth (Bill, Q875: "removed"): the records worked out from its figures.
    from apps.accounts.services.value_erosion import remove_automatic
    remove_automatic(document)
    _refuse_if_waiting(document)


@transaction.atomic
def take_again(document) -> None:
    from apps.transactions.services import line_serials
    kind = document._meta.model_name
    if kind == 'cash':
        from apps.transactions.services.cash.cash_pending import refresh_cash_available
        refresh_cash_available(document)
    elif kind in MOVES:
        for line in _lines(document):
            held = _number(line.quantity, 'cancel')
            if held:
                # A serialized line gave its units up when it ended: it holds what it has now, and a person names the rest (Q860).
                again = line_serials.held_again(line, f'{kind}_line', held)
                line.quantity = {**{k: v for k, v in line.quantity.items() if k != 'cancel'}, 'active': again}
                line.save()
        _settle_figures(document)
    else:
        ended = (document.metadata or {}).get('ended') or {}
        for line in _lines(document):
            if line.pk in (ended.get('lines') or []):
                line.quantity = {**line.quantity, 'is_complete': False}
                line.save()
        if 'ended' in (document.metadata or {}):
            # Used once: a line a person completes after this is not one the next set-back opens.
            document.refresh_from_db()
            document.metadata = {k: v for k, v in (document.metadata or {}).items() if k != 'ended'}
            document.save(update_fields=['metadata', 'dt_modified', 'version'])
    # Its figures stand again, so the records worked out from them are worked out again (value_erosion.rebuild_automatic).
    from apps.accounts.services.value_erosion import rebuild_automatic
    document.refresh_from_db()
    rebuild_automatic(document)


def _still_to_land(document, line) -> bool:
    """Goods received in the save that ended the receipt have no layer yet: the save is refused (reversal.refuse_ended)."""
    from apps.transactions.models.base_line_model import line_item_id
    from apps.transactions.services.line_door import _is_tracked
    return document._meta.model_name == 'receipt' and not line.inventory_layer_id and _is_tracked(line_item_id(line))


def _refresh_org(document) -> None:
    """The figures kept on its customer or vendor, once its lines and totals are settled: what an order still has to invoice is one."""
    from apps.accounts.services.ledger_balance import refresh_org_balances
    from apps.core.services import unit_of_work as uow
    ids = tuple(sorted({i for i in (getattr(document, 'customer_id', None), getattr(document, 'vendor_id', None)) if i}))
    if ids and not uow.defer(('org_figures', ids), lambda: refresh_org_balances(ids)):
        refresh_org_balances(ids)


def _settle_figures(document) -> None:
    """Totals now, not when the save closes: a charge with no quantity (shipping) moves no line, and is owed no more either."""
    from apps.transactions.services.fulfillment.packages import follow_invoice
    from apps.transactions.services.pricing.totals_compute import recalculate_totals
    recalculate_totals(document.pk, document._meta.model_name)
    if document._meta.model_name == 'invoice' and is_ended(document):
        follow_invoice(document)


def _release(document) -> None:
    """Every open line is completed, and which they were is kept, so setting the document back opens those and no others."""
    ticked = []
    for line in _lines(document):
        # A workorder's line has nothing left to do once it is done, and would again when its work is undone.
        if (line.quantity or {}).get('is_complete') or not (_number(line.quantity, 'remaining') or _acts(document) and line.events):
            continue
        line.quantity = {**line.quantity, 'is_complete': True}
        line.save()
        ticked.append(line.pk)
    if ticked:
        document.refresh_from_db()
        # Added to what an earlier save of the ended document ticked (a line added since), not in its place.
        before = ((document.metadata or {}).get('ended') or {}).get('lines') or []
        document.metadata = {**(document.metadata or {}), 'ended': {'lines': sorted({*before, *ticked})}}
        document.save(update_fields=['metadata', 'dt_modified', 'version'])


def _undo_work(workorder, reason: str) -> None:
    """The last line that moved first: what was built comes off the shelf before its parts go back on."""
    from apps.core.models import Pending
    from apps.transactions.models.base_line_model import line_item_id
    from apps.transactions.services.line_door import _write
    last = {}
    for pk, line_id in Pending.objects.filter(config__source_type='workorder', config__source_id=workorder.pk,
                                              config__has_key='event').order_by('pk').values_list('pk', 'config__line_id'):
        last[line_id] = pk
    for line in sorted(_lines(workorder), key=lambda l: last.get(l.pk, 0), reverse=True):
        moved = round(sum(float((e or {}).get('qty') or 0) for e in line.events or []), 6)
        layers = [{'layer_id': layer_id, **held} for layer_id, held in _on_layers(line).items()]
        short = _short(line)
        if not (moved or layers or short):
            continue
        event = {'kind': UNDONE, 'qty': -moved, 'reason': reason}
        cost = sum(float((e or {}).get('cost') or 0) for e in line.events if not (e or {}).get('consumed'))
        if cost:
            event['cost'] = -cost                       # labor: no stock, its cost is on the event
        tracked = bool(layers or short)
        _write(line, line_item_id(line), {'on_hand': -moved} if tracked else {}, reason=UNDONE,
               layer=[{'undo': {'layers': layers, 'short': short}}] if tracked else None, event_extra=event)


def _refuse_if_waiting(document) -> None:
    """All of it now, or none: a stock change that could not be made because another save holds the item takes the whole back."""
    from apps.core.models import Pending
    from apps.core.models.pending import INVENTORY_PURPOSES
    if Pending.objects.filter(model_name='item', purpose__in=INVENTORY_PURPOSES, dt_processed=0,
                              config__source_type=document._meta.model_name, config__source_id=document.pk).exists():
        raise Refused(409, 'item_locked', f'Nothing was changed: another save holds an item of this {document._meta.model_name}, so its '
                                          f'stock could not go back. Try again.', {'id': document.pk})


# ── what ended before this rule ──

def still_counted() -> List[Dict[str, Any]]:
    """The documents that ended, are not journalized, and still hold what they did: {document, what, have}. ``have`` is the money still
    counted; 0 when only stock is out of place. The erosion records worked out from its figures are money still counted, in the
    erosion reports (Q875): an order or a quote is listed for those alone."""
    from collections import defaultdict
    from django.apps import apps as dj_apps
    from apps.accounts.models import Erosion, Ledger
    from apps.transactions.services.cash import cash_door
    eroded: Dict[tuple, float] = defaultdict(float)
    for source, source_id, amount in Erosion.objects.filter(is_auto=True).values_list('source_model', 'source_id', 'amount'):
        eroded[(source, source_id)] += float(amount or 0)

    def erosion(document) -> tuple:
        lost = round(eroded.get((document._meta.model_name, document.pk), 0), 2)
        return lost, (f'{lost:.2f} in erosion records' if lost else None)
    out = []
    for name in ('Quote', 'Order'):
        model = dj_apps.get_model('transactions', name)
        ids = [pk for kind, pk in eroded if kind == name.lower()]
        for document in model.objects.filter(ended_out_of_the_gl(model), pk__in=ids).order_by('pk'):
            lost, said = erosion(document)
            if said:
                out.append({'document': document, 'what': said, 'have': lost})
    for name in ('Invoice', 'Receipt', 'WorkOrder', 'Cash'):
        model = dj_apps.get_model('transactions', name)
        for document in model.objects.filter(ended_out_of_the_gl(model)).order_by('pk'):
            kind = document._meta.model_name
            owed = round(sum(float(v or 0) for v in Ledger.objects.filter(model_name=kind, parent_id=document.pk)
                             .values_list('value_available', flat=True)), 2)
            what: List[Optional[str]] = [f'{owed:.2f} in the ledger' if owed else None]
            have = owed
            if kind == 'cash':
                have = float(document.available or 0)
                what.append(f'{have:.2f} available to apply' if have else None)
                on = sum(abs(float(cash_door.live(p))) for p in _applied(cash=document))
                what.append(f'{on:.2f} applied' if on else None)
                have = round(have + on, 2)
            elif kind in MOVES:
                have = float((document.totals or {}).get('balance') or 0)
                what.append(f'{have:.2f} as its own balance' if have else None)
                quantity = sum(abs(_number(line.quantity)) for line in _lines(document))
                what.append(f'{quantity:g} {"billed" if kind == "invoice" else "received"} on its lines' if quantity else None)
            else:
                moved = [line for line in _lines(document) if round(sum(float((e or {}).get('qty') or 0) for e in line.events or []), 6)]
                what.append(f'the stock that {len(moved)} of its lines moved' if moved else None)
            lost, said = erosion(document)
            what.append(said)
            if any(what):
                out.append({'document': document, 'what': ', '.join(w for w in what if w), 'have': round(have + lost, 2)})
    return out
