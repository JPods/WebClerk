"""Inventory layer services — costing, movement, counting, and analysis.

Improvements over WC2:
  1. Partial-consume bug fixed — cost accumulated for every partial layer drain
  2. Costing method per item, not global (item.config.costing_method)
  3. Layer splitting preserves lineage (source.parent_layer_id)
  4. Count-by-exception with ABC classification (Alice-driven schedule)
  5. Two-phase blind counting (hide expected qty until phase 2)
  6. Negative inventory creates an Action alert, not just a synthetic layer
  7. Pending event heartbeat — Alice monitors orphaned events
  8. Landed cost flows from PO receipt at create time
  9. Transfers are atomic — both sides or neither
  10. Margin velocity as a nightly Alice metric

Pipeline: stage event → apply to ledger → tally (async) → update item + site buckets + GL
"""
from __future__ import annotations

import logging
import uuid
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from datetime import date, timedelta
from typing import Optional
from django.db import transaction
from django.db.models import Sum, F, Q
from django.utils import timezone

from apps.products.models.inventory_layer import (
    InventoryLayer, InventoryMovement, SiteInventory,
    default_cost,
)
from apps.products.models.warehouse import Warehouse
from apps.products.models.item import Item

logger = logging.getLogger(__name__)


COST_DECIMALS = Decimal('0.0001')


# ---------------------------------------------------------------------------
# 1. Create layer (receipt)
# ---------------------------------------------------------------------------

@transaction.atomic
def create_layer(
    item_id: int,
    warehouse_id: int,
    qty: Decimal,
    unit_cost: Decimal,
    *,
    parent_model: str = '',
    parent_id: Optional[int] = None,
    lot: str = '',
    serial_batch: str = '',
    freight: Decimal = Decimal('0'),
    duty: Decimal = Decimal('0'),
    handling: Decimal = Decimal('0'),
    vat: Decimal = Decimal('0'),
    serial_numbers: Optional[list] = None,
    reason: str = 'Receipt',
    recalc: bool = True,
    movement_metadata: Optional[dict] = None,
) -> InventoryLayer:
    """Create a new inventory layer on receipt. Landed cost computed at create time (#8)."""
    item = Item.objects.get(id=item_id)
    warehouse = Warehouse.objects.get(id=warehouse_id)

    # Get prior moving average for trend calculation
    prior_avg = _get_item_avg_cost(item)

    layer = InventoryLayer(
        item=item,
        item_ida=item.ida or '',
        warehouse=warehouse,
        quantity={'received': float(qty), 'issued': 0, 'scrapped': 0},
        lot=lot,
        serial_batch=serial_batch,
        serial_numbers=serial_numbers or [],
        parent_model=parent_model,
        parent_id=parent_id,
    )
    # Landed cost computed at receipt time (#8)
    layer.update_cost_after_receipt(
        unit_po=float(unit_cost),
        freight=float(freight),
        duty=float(duty),
        handling=float(handling),
        vat=float(vat),
        prior_moving_avg=float(prior_avg),
    )
    layer.save()

    # Post receipt movement to ledger
    InventoryMovement.objects.create(
        item=item,
        warehouse=warehouse,
        inventory_layer=layer,
        site_code=warehouse.site_code,
        movement_type=InventoryMovement.MOVEMENT_RECEIPT,
        quantity=qty,
        reason=reason,
        parent_model=parent_model,
        parent_id=parent_id,
        **({'metadata': movement_metadata} if movement_metadata else {}),
    )

    # Update item average cost (the applier recalculates once per apply instead)
    if recalc:
        recalc_average_cost(item_id)

    return layer


# ---------------------------------------------------------------------------
# 2. Consume FIFO / LIFO (with partial-consume bug fix #1)
# ---------------------------------------------------------------------------

@transaction.atomic
def consume_fifo(
    item_id: int,
    qty: Decimal,
    *,
    warehouse_id: Optional[int] = None,
    reason: str = 'Issue',
    parent_model: str = '',
    parent_id: Optional[int] = None,
    recalc: bool = True,
) -> dict:
    """Consume qty using FIFO (oldest layers first). Returns the consumption (see _consume).

    FIX #1: WC2 missed cost on partial layer consumption. Every unit drained
    contributes to total_cost regardless of whether the layer is fully or
    partially consumed.
    """
    return _consume(item_id, qty, order='id', warehouse_id=warehouse_id, reason=reason,
                    parent_model=parent_model, parent_id=parent_id, recalc=recalc)


@transaction.atomic
def consume_lifo(
    item_id: int,
    qty: Decimal,
    *,
    warehouse_id: Optional[int] = None,
    reason: str = 'Issue',
    parent_model: str = '',
    parent_id: Optional[int] = None,
    recalc: bool = True,
) -> dict:
    """Consume qty using LIFO (newest layers first). Returns the consumption (see _consume)."""
    return _consume(item_id, qty, order='-id', warehouse_id=warehouse_id, reason=reason,
                    parent_model=parent_model, parent_id=parent_id, recalc=recalc)


def consume_by_item_method(
    item_id: int,
    qty: Decimal,
    **kwargs,
) -> dict:
    """Consume using the item's configured costing method (#2); the result names the method."""
    item = Item.objects.get(id=item_id)
    method = _get_costing_method(item)
    if method in ('lifo', 'last'):
        # Last cost: consume LIFO but cost at last receipt price
        result = consume_lifo(item_id, qty, **kwargs)
    else:  # fifo, and average (walked FIFO)
        result = consume_fifo(item_id, qty, **kwargs)
    return {**result, 'method': method}


def _consume(
    item_id: int,
    qty: Decimal,
    order: str,
    *,
    warehouse_id: Optional[int] = None,
    reason: str = 'Issue',
    parent_model: str = '',
    parent_id: Optional[int] = None,
    recalc: bool = True,
) -> dict:
    """Internal consume implementation. Walks layers in given order.

    Returns {cost, batch_id, layers: [{layer_id, qty, unit_cost}], short}: what each layer
    gave, and how much the layers could not (the shortfall, left as an open deficit Pending).

    Locks without waiting: a locked item or layer raises LayerLocked (409 layer_locked)
    instead of blocking behind another save's transaction (defect B-6).
    """
    from django.db import DatabaseError
    from apps.core.models.pending import LayerLocked

    batch_id = str(uuid.uuid4())
    try:
        item = Item.objects.select_for_update(nowait=True).get(id=item_id)
        qs = InventoryLayer.objects.filter(item=item).exclude(
            quantity__issued__gte=F('quantity__received')  # skip fully consumed
        ).order_by(order)
        if warehouse_id:
            qs = qs.filter(warehouse_id=warehouse_id)
        # Walk layers — can't use JSON F expressions for remaining, so use Python
        layers = list(qs.select_for_update(nowait=True))
    except DatabaseError as e:
        raise LayerLocked(item_id=item_id) from e
    total_cost = Decimal('0')
    remaining = qty
    taken = []

    for layer in layers:
        avail = layer.remaining_qty()
        if avail <= 0:
            continue
        take = min(Decimal(str(avail)), remaining)

        # FIX #1: Always accumulate cost, including partial consumption
        unit_cost = layer.unit_cost()
        total_cost += take * unit_cost

        layer.mark_issue(take)
        layer.save(update_fields=['quantity'])
        taken.append({'layer_id': layer.pk, 'qty': float(take), 'unit_cost': float(unit_cost)})

        # Post movement for this layer
        InventoryMovement.objects.create(
            item=item,
            warehouse=layer.warehouse,
            inventory_layer=layer,
            site_code=layer.warehouse.site_code,
            movement_type=InventoryMovement.MOVEMENT_ISSUE,
            quantity=-take,
            reason=reason,
            parent_model=parent_model,
            parent_id=parent_id,
        )

        remaining -= take
        if remaining <= 0:
            break

    # A shortage is recorded as what it is: an open deficit Pending, the note of the defect
    # until receipts fill it (Bill, 2026-09-21), which check_balances already reads. The
    # synthetic layer this made (received = issued = the shortfall) hid it in the layers
    # instead (defect B-6).
    if remaining > 0:
        from apps.core.models.pending import DEFICIT_PURPOSE, Pending
        avg_cost = _get_item_avg_cost(item)
        total_cost += remaining * avg_cost
        Pending.objects.create(
            purpose=DEFICIT_PURPOSE, model_name='item', record_id=str(item.pk),
            name=f'Short {remaining} of {item.ida or item.pk}'[:120],
            changes={'deficit_qty': float(remaining), 'unit_cost': float(avg_cost),
                     'batch_id': batch_id, 'reason': reason,
                     'parent_model': parent_model, 'parent_id': parent_id},
        )
        _create_deficit_alert(item, remaining, batch_id, reason)

    # Recalculate average cost after consumption (the applier does it once per apply)
    if recalc:
        recalc_average_cost(item_id)

    return {'cost': total_cost, 'batch_id': batch_id, 'layers': taken,
            'short': float(remaining) if remaining > 0 else 0.0}


# ---------------------------------------------------------------------------
# 3. Average cost recalculation
# ---------------------------------------------------------------------------

def stock_values(item_ids) -> dict:
    """{item_id: what its stock is worth}: each layer's remaining at the layer's own unit cost. An item
    with no layer left is not in it."""
    values: dict = {}
    for layer in InventoryLayer.objects.filter(item_id__in=item_ids).only('id', 'item_id', 'quantity', 'cost'):
        remaining = Decimal(str(layer.remaining_qty()))
        if remaining > 0:
            values[layer.item_id] = values.get(layer.item_id, Decimal('0')) + remaining * layer.unit_cost()
    return values


#: The parent of a layer that a receipt line made: the goods a vendor was paid for.
RECEIVED_BY = 'receiptline'


#: On a layer a receipt line made (layer cost.last_before): the receipt has offered its price as the item's last cost,
#: and this is the figure it wrote over. It is what the receipt gives back when it ends while its price is still the
#: item's last cost.
LAST_BEFORE = 'last_before'


def _paid(layer) -> Decimal:
    return Decimal(str((layer.cost or {}).get('unit_po') or 0)).quantize(COST_DECIMALS)


def _stands(layer) -> bool:
    return Decimal(str((layer.quantity or {}).get('received') or 0)) > 0 and _paid(layer) > 0


def _offered(layer) -> bool:
    return LAST_BEFORE in (layer.cost or {})


def _is(figure, paid: Decimal) -> bool:
    try:
        return figure is not None and Decimal(str(figure)).quantize(COST_DECIMALS) == paid
    except ArithmeticError:
        return False


def _keep(layer, cost: dict) -> None:
    """A queryset update, as the item's is: no signal inside the applier's transaction. By the layer's own class, so
    the upgrade's migration writes through the same line."""
    layer.cost = cost
    type(layer)._default_manager.filter(pk=layer.pk).update(cost=cost)


def _forget(layer) -> None:
    if _offered(layer):
        _keep(layer, {k: v for k, v in layer.cost.items() if k != LAST_BEFORE})


def receipt_layers(item_id: int) -> list:
    """The layers receipt lines made for the item, newest first."""
    return list(InventoryLayer.objects.filter(item_id=item_id, parent_model=RECEIVED_BY).order_by('-pk'))


def newest_standing(layers):
    """Of an item's receipt layers, newest first: the newest that still holds what it received, or None."""
    return next((layer for layer in layers if _stands(layer)), None)


def last_receipt_cost(item_id: int) -> Optional[Decimal]:
    """What the item cost per unit the last time it was received: the price paid on the newest layer a receipt line
    made that still holds what it received, the line's unit after its discount (layer cost.unit_po; freight and duty
    are the landed cost's, not this one's). None when no receipt stands for the item."""
    newest = newest_standing(receipt_layers(item_id))
    return _paid(newest) if newest is not None else None


def offer_last_cost(layer, cost: dict) -> None:
    """The receipt of this layer offers its price as the item's last cost, once: ``cost['last']`` takes it, and the
    layer keeps the figure it wrote over."""
    if not _offered(layer):
        _keep(layer, {**(layer.cost or {}), LAST_BEFORE: cost.get('last')})
        cost['last'] = float(_paid(layer))


def settle_last_cost(layers: list, cost: dict) -> None:
    """Set ``cost['last']``, an item's cost as read, from its receipt layers (newest first) as they now stand.

    Bill, Q907: "We offer the last cost, but if the user overrides, we accept." A receipt offers its price once,
    when it is received. After that the figure is the item's: a sale, a count, a recalculation does not write it,
    so what a person types holds until a newer receipt offers its own.

    A receipt that ends gives back what it did (Bill, 2026-12-29; ended.py): while its price is still the item's
    last cost, the figure goes back to what that receipt wrote over, a person's figure or an earlier receipt's, and
    on through every ended receipt whose price that then is. A figure typed over the receipt's price is nobody's to
    give back: it is left, and the ended receipt keeps nothing.

    A canceled receipt set back is received again: if it is the item's newest it offers again.
    """
    if not layers:
        return
    while True:
        # Whose price the figure is: the newest receipt that offered it. One that stands keeps it.
        whose = next((layer for layer in layers if _offered(layer) and _is(cost.get('last'), _paid(layer))), None)
        if whose is None or _stands(whose):
            break
        cost['last'] = whose.cost[LAST_BEFORE]
        _forget(whose)
    for layer in layers:
        # An ended receipt whose price is not the figure, and that no other receipt wrote over, has nothing to give.
        if _offered(layer) and not _stands(layer) and not any(
                _offered(other) and other is not layer and _is(other.cost[LAST_BEFORE], _paid(layer)) for other in layers):
            _forget(layer)
    if _stands(layers[0]):
        offer_last_cost(layers[0], cost)


def _write_item_cost(item, cost: dict) -> None:
    """Write the item's cost as its stock moved it, and the margin that follows from it (Item.save's own formula): a
    receipt moved the last cost and left margin_pct at the cost before it (live test 2027-01-01)."""
    from apps.core.services import cost_log
    from apps.products.services.price_resolver import resolve_cost
    cost_log.about_to_write(Item, item.pk)          # a queryset update passes no signal: an agent's act reads it first
    item.cost = cost
    margin, column = resolve_cost(item).margin_pct, Item._meta.get_field('margin_pct')
    if margin is not None and abs(margin) >= 10 ** (column.max_digits - column.decimal_places):
        # An item listed at a cent and bought at 500: the goods are received all the same.
        logger.warning('item %s: a margin of %s%% is too large to store; it is left unknown', item.pk, margin)
        margin = None
    Item.objects.filter(pk=item.pk).update(cost=cost, margin_pct=margin)


def reoffer_last_cost(layer, was) -> None:
    """A receipt's cost corrected before it is journalized: where its old price is still the item's last cost, the
    corrected one is. A figure a person typed over it is left."""
    if not _offered(layer):
        return
    item = Item.objects.only('id', 'cost').get(pk=layer.item_id)
    cost = dict(item.cost) if isinstance(item.cost, dict) else {}
    if _is(cost.get('last'), Decimal(str(was or 0)).quantize(COST_DECIMALS)) and not _is(cost.get('last'), _paid(layer)):
        cost['last'] = float(_paid(layer))
        _write_item_cost(item, cost)


def recalc_average_cost(item_id: int) -> Decimal:
    """Weighted average cost across all layers with remaining qty; and, from the same layers, the item's last
    cost where a receipt offers it or gives it back (settle_last_cost). Both are the stock services' figures on an
    item (cost_log SERVERS_IN_A_COMMAND), kept in this one place: every change to an item's layers ends here.

    A receipt moved the average and left cost.last where it was, and as shipped a new line starts from cost.last
    (company profile unit_cost_default 'last'), so "today's cost" on a new order, a clone or a re-priced line was the
    cost before the receipt (browser walk 2026-12-31, defect 36). A receipt offers its price; a figure a person
    types after holds (Q907)."""
    layers = InventoryLayer.objects.filter(item_id=item_id)
    total_value = Decimal('0')
    total_qty = Decimal('0')

    for layer in layers:
        remaining = Decimal(str(layer.remaining_qty()))
        if remaining <= 0:
            continue
        unit_cost = layer.unit_cost()
        total_value += remaining * unit_cost
        total_qty += remaining

    avg = (total_value / total_qty).quantize(COST_DECIMALS) if total_qty > 0 else Decimal('0')

    # Update item.cost.avg. A queryset update: the item's own save would run its signals inside
    # the applier's transaction. A failure raises (plan §16c.6) — it used to pass silently.
    item = Item.objects.only('id', 'cost').get(id=item_id)
    cost = dict(item.cost) if isinstance(item.cost, dict) else {}
    cost['avg'] = float(avg)
    settle_last_cost(receipt_layers(item_id), cost)
    _write_item_cost(item, cost)

    return avg


def give_back(item_id: int, consumed: list, qty: Decimal, *, reason: str = 'Given back',
              parent_model: str = '', parent_id: Optional[int] = None) -> dict:
    """Return qty to the layers a line consumed, newest consumption first, at the costs taken.

    ``consumed`` is the line's history, oldest first: each entry {layer_id, qty, unit_cost}, a
    give-back entered negative. The net still out per layer is what can come back. Returns
    {layers: [{layer_id, qty, unit_cost}] (qty negative: back on the shelf), cost, unplaced}; what
    the history cannot place (a line older than its events) is left to the caller.
    """
    from django.db import DatabaseError
    from apps.core.models.pending import LayerLocked

    out: dict = {}
    order: list = []
    for entry in consumed:
        lid = entry.get('layer_id')
        if not lid:
            continue
        out[lid] = out.get(lid, Decimal('0')) + Decimal(str(entry.get('qty') or 0))
        if lid in order:
            order.remove(lid)
        order.append(lid)
    costs = {e.get('layer_id'): Decimal(str(e.get('unit_cost') or 0)) for e in consumed if e.get('layer_id')}

    left = Decimal(str(qty))
    back, cost = [], Decimal('0')
    for lid in reversed(order):
        if left <= 0:
            break
        take = min(out[lid], left)
        if take <= 0:
            continue
        try:
            layer = InventoryLayer.objects.select_for_update(nowait=True).select_related(
                'warehouse').get(pk=lid)
        except InventoryLayer.DoesNotExist:
            continue                       # the layer is gone; the rest is the caller's
        except DatabaseError as e:
            raise LayerLocked(lid, item_id=item_id) from e
        layer.mark_issue(-take)
        layer.save(update_fields=['quantity'])
        InventoryMovement.objects.create(
            item_id=item_id, warehouse=layer.warehouse, inventory_layer=layer,
            site_code=layer.warehouse.site_code, movement_type=InventoryMovement.MOVEMENT_ADJUST,
            quantity=take, reason=reason[:120], parent_model=parent_model,
            parent_id=parent_id)
        back.append({'layer_id': lid, 'qty': float(-take), 'unit_cost': float(costs.get(lid, 0))})
        cost += take * costs.get(lid, Decimal('0'))
        left -= take
    return {'layers': back, 'cost': -cost, 'unplaced': float(left)}


def settle_deficit(item_id: int, qty: Decimal, *, source_pending_id: Optional[int] = None) -> Decimal:
    """Take qty off the item's open deficits, oldest first; what is left over is returned.

    A deficit Pending is never edited: each settlement is an entry in its
    metadata.incremental_apply, and it closes when nothing remains (Pending.incremental_remaining).
    """
    from apps.core.models.pending import DEFICIT_PURPOSE, Pending
    left = Decimal(str(qty))
    for p in (Pending.objects.select_for_update()
              .filter(purpose=DEFICIT_PURPOSE, record_id=str(item_id), dt_processed=0).order_by('id')):
        if left <= 0:
            break
        open_qty = p.incremental_remaining('deficit_qty')
        take = min(open_qty, left)
        if take <= 0:
            continue
        meta = dict(p.metadata or {})
        meta['incremental_apply'] = list(meta.get('incremental_apply') or []) + [
            {'qty': float(take), 'source_pending_id': source_pending_id}]
        p.metadata = meta
        fields = ['metadata', 'dt_modified', 'version']
        if open_qty - take <= 0:
            p.mark_processed(save=False)
            fields.append('dt_processed')
        p.save(update_fields=fields)
        left -= take
    return left


def _short_posted(deficit) -> bool:
    """Has the document that took this deficit short posted it (at the deficit's unit cost)?"""
    from django.apps import apps as dj_apps
    changes = deficit.changes or {}
    parent_model, parent_id = changes.get('parent_model'), changes.get('parent_id')
    if parent_model == 'invoiceline':
        line = dj_apps.get_model('transactions', 'InvoiceLine').objects.filter(pk=parent_id).only('invoice_id').first()
        return bool(line and dj_apps.get_model('transactions', 'Invoice').objects.filter(
            pk=line.invoice_id).exclude(dt_journaled=0).exists())
    if parent_model == 'workorderline':
        line = dj_apps.get_model('transactions', 'WorkOrderLine').objects.filter(pk=parent_id).only('workorder_id').first()
        if line is None:
            return False
        from apps.accounts.services.journalize import _standing_event_ids
        return f'deficit-{deficit.pk}' in _standing_event_ids(
            dj_apps.get_model('accounts', 'GlJournal'), line.workorder_id, 'workorder')
    return False


def fills_of(deficit_ids) -> list:
    """[(fill, movement)] of these shortages: each time stock that came in filled one (fill_deficits), with the
    movement that issued it from the layer that came in."""
    return [(move.metadata['deficit_fill'], move) for move in InventoryMovement.objects.select_related(
        'inventory_layer').filter(metadata__deficit_fill__deficit_id__in=list(deficit_ids)).order_by('pk')]


def left_to_the_document(deficit_ids) -> dict:
    """{deficit id: cost} of these shortages that their fills left to the document that took them short: each fill made
    while that document stood posted (short_posted), at the shortage's unit cost. The receipt's journal posts only the
    difference to its layer's cost for those (journalize._shortage_filled), so the document's own journal carries this
    part every time it posts: unjournalized and journalized again, it posts what it posted the first time."""
    left: dict = {}
    for part in short_parts(deficit_ids=deficit_ids):
        if part['filled'] and part['documents']:
            left[part['deficit'].pk] = left.get(part['deficit'].pk, Decimal('0')) + part['qty'] * part['unit_cost']
    return left


def short_parts(parent_model: str = '', line_ids=(), *, deficit_ids=None) -> list:
    """What these lines took before it was there, in parts, each at the unit cost it went out at:
    [{deficit, line_id, qty, unit_cost, filled, documents, source}], oldest shortage first.

    - still open: at the shortage's unit cost, the document's to post (``documents``);
    - filled while the document stood posted: at the shortage's unit cost, still the document's (the receipt posts
      only the difference to its own cost);
    - filled before the document posted: at the cost of the layer that filled it, which the receipt's journal posts
      whole; the document posts nothing for it.
    ``source`` names the shortage, open or filled, so what a credit memo has brought back of it is found again
    (taken_out)."""
    from apps.core.models.pending import DEFICIT_PURPOSE, Pending
    if deficit_ids is not None:
        deficits = list(Pending.objects.filter(purpose=DEFICIT_PURPOSE, pk__in=list(deficit_ids)).order_by('pk'))
    else:
        deficits = list(Pending.objects.filter(purpose=DEFICIT_PURPOSE, changes__parent_model=parent_model,
                                               changes__parent_id__in=list(line_ids)).order_by('pk'))
    filled: dict = {}
    for fill, move in fills_of([d.pk for d in deficits]):
        filled.setdefault(fill['deficit_id'], []).append((fill, move))
    parts = []
    for deficit in deficits:
        changes = deficit.changes or {}
        line_id = changes.get('parent_id')
        still = Decimal('0') if deficit.dt_processed else Decimal(str(deficit.incremental_remaining('deficit_qty')))
        if still > 0:
            parts.append({'deficit': deficit, 'line_id': line_id, 'qty': still, 'filled': False, 'documents': True,
                          'unit_cost': Decimal(str(changes.get('unit_cost') or 0)), 'source': f'short:{deficit.pk}'})
        for fill, move in filled.get(deficit.pk, []):
            theirs = bool(fill.get('short_posted'))
            landed = Decimal(str(((move.inventory_layer.cost if move.inventory_layer else {}) or {}).get('landed') or 0))
            parts.append({'deficit': deficit, 'line_id': line_id, 'qty': Decimal(str(fill['qty'])), 'filled': True,
                          'documents': theirs, 'unit_cost': Decimal(str(fill['unit_cost'])) if theirs else landed,
                          'source': f'short:{deficit.pk}'})
    return parts


#: The mark on a movement that brought goods back for a credit memo: {line_id, source}, the invoice line they
#: were sold on and the part of what it took (a layer, a shortage) they are the return of.
CREDIT = 'credit'


def taken_out(line_ids) -> list:
    """What these invoice lines took out of stock and no credit memo has brought back yet, in parts, each at the
    unit cost it went out at (Bill, 2026-12-30, Q884: a credit memo returns goods at the cost the invoice took
    out): [{line_id, source, qty, unit_cost}]. The same figures the invoice's journal posts as cost of goods
    (journalize._invoice_cost_of_goods): each layer it consumed at the layer's landed cost, and what it took short
    (short_parts). Less what movements marked CREDIT for the line have returned of each part."""
    line_ids = [int(i) for i in line_ids]
    if not line_ids:
        return []
    layers: dict = {}
    for move in InventoryMovement.objects.select_related('inventory_layer').filter(
            parent_model='invoiceline', parent_id__in=line_ids, inventory_layer__isnull=False).order_by('pk'):
        key = (move.parent_id, f'layer:{move.inventory_layer_id}')
        part = layers.setdefault(key, {'line_id': move.parent_id, 'source': key[1], 'qty': Decimal('0'),
                                       'unit_cost': Decimal(str((move.inventory_layer.cost or {}).get('landed') or 0))})
        part['qty'] -= Decimal(str(move.quantity))
    # A shortage's parts the document posts come first: they are what a memo made before a fill brought back.
    shorts = sorted(short_parts('invoiceline', line_ids), key=lambda part: not part['documents'])
    parts = list(layers.values()) + [{'line_id': int(short['line_id']), 'source': short['source'], 'qty': short['qty'],
                                      'unit_cost': short['unit_cost']} for short in shorts]
    back: dict = {}
    for line_id, source, qty in InventoryMovement.objects.filter(
            **{f'metadata__{CREDIT}__line_id__in': line_ids}).values_list(
            f'metadata__{CREDIT}__line_id', f'metadata__{CREDIT}__source', 'quantity'):
        back[(line_id, source)] = back.get((line_id, source), Decimal('0')) + Decimal(str(qty))
    for part in parts:
        key = (part['line_id'], part['source'])
        returned = min(max(back.get(key, Decimal('0')), Decimal('0')), max(part['qty'], Decimal('0')))
        part['qty'] -= returned
        back[key] = back.get(key, Decimal('0')) - returned
    return [part for part in parts if part['qty'] > 0]


def split_return(line_ids, qty: Decimal) -> tuple:
    """(parts, rest): how a return of ``qty`` credited to these invoice lines goes back. Each part of what they
    took out and still have out (taken_out) takes its share, in proportion to what it has out, so the return
    costs per unit what the sale cost per unit; the last part takes the remainder of the rounding. ``rest`` is
    what the lines never took, or already had back: it comes back as a return that names no invoice line does."""
    qty = Decimal(str(qty))
    parts = taken_out(line_ids)
    total = sum((part['qty'] for part in parts), Decimal('0'))
    if total <= 0 or qty <= 0:
        return [], qty
    if qty >= total:
        return parts, qty - total
    shared, left = [], qty
    for part in parts[:-1]:
        share = min((qty * part['qty'] / total).quantize(COST_DECIMALS, rounding=ROUND_HALF_UP), left)
        if share > 0:
            shared.append({**part, 'qty': share})
            left -= share
    last = min(left, parts[-1]['qty'])
    if last > 0:
        shared.append({**parts[-1], 'qty': last})
    return shared, left - last


def _short_target(deficit) -> str:
    """Where the shortage's cost went: cost of goods for a sale, WIP or scrap for a workorder."""
    from django.apps import apps as dj_apps
    changes = deficit.changes or {}
    if changes.get('parent_model') != 'workorderline':
        return 'cogs'
    line = dj_apps.get_model('transactions', 'WorkOrderLine').objects.filter(
        pk=changes.get('parent_id')).only('line_type').first()
    return 'scrap' if line is not None and line.line_type == 'scrap' else 'wip'


def fill_deficits(layer, *, parent_model: str, parent_id) -> list[dict]:
    """A receipt's new layer fills the item's open shortages first, oldest first (Bill, 2026-11-02:
    "I must ship an invoice. The product arrived, but was not yet received. So I ship it ... an
    adjustment must be made when the receipt is processed").

    Each fill issues from the layer (one movement, parented to the receipt line) and is recorded on
    the deficit. The movement carries what the receipt's journal needs to true up the cost: the
    deficit's unit cost, whether its document already posted the shortage at that cost, and where
    the cost went. That answer is fixed here: from then on the shortage's cost is the document's to
    post and the difference the receipt's, whichever is journalized, unjournalized or journalized
    again, and in whatever order (left_to_the_document). Returns the fills.
    """
    from apps.core.models.pending import DEFICIT_PURPOSE, Pending
    fills = []
    room = Decimal(str(layer.remaining_qty()))
    for p in (Pending.objects.select_for_update()
              .filter(purpose=DEFICIT_PURPOSE, record_id=str(layer.item_id), dt_processed=0).order_by('id')):
        if room <= 0:
            break
        take = min(p.incremental_remaining('deficit_qty'), room)
        if take <= 0:
            continue
        fill = {'deficit_id': p.pk, 'qty': float(take),
                'unit_cost': float((p.changes or {}).get('unit_cost') or 0),
                'short_posted': _short_posted(p), 'target': _short_target(p)}
        layer.mark_issue(take)
        layer.save(update_fields=['quantity'])
        move = InventoryMovement.objects.create(
            item_id=layer.item_id, warehouse=layer.warehouse, inventory_layer=layer,
            site_code=layer.warehouse.site_code, movement_type=InventoryMovement.MOVEMENT_ISSUE,
            quantity=-take, reason=f'Fills shortage #{p.pk}'[:120],
            parent_model=parent_model, parent_id=parent_id, metadata={'deficit_fill': fill})
        meta = dict(p.metadata or {})
        meta['incremental_apply'] = list(meta.get('incremental_apply') or []) + [
            {'qty': float(take), 'movement_id': move.pk, 'layer_id': layer.pk}]
        p.metadata = meta
        fields = ['metadata', 'dt_modified', 'version']
        if p.incremental_remaining('deficit_qty') <= 0:
            p.mark_processed(save=False)
            fields.append('dt_processed')
        p.save(update_fields=fields)
        fills.append({**fill, 'movement_id': move.pk})
        room -= take
    return fills


# ---------------------------------------------------------------------------
# 6. Count check — two-phase blind counting (#5)
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# 7. ABC classification for cycle counting (#4)
# ---------------------------------------------------------------------------

def classify_abc(item_ids: Optional[list[int]] = None) -> dict[int, str]:
    """Classify items into A/B/C based on margin velocity.

    A = top 20% by margin velocity (count weekly)
    B = middle 30% (count monthly)
    C = bottom 50% (count quarterly)

    Returns {item_id: 'A'|'B'|'C'}
    """
    velocities = compute_margin_velocity(item_ids)
    if not velocities:
        return {}

    # Sort by velocity descending
    sorted_items = sorted(velocities.items(), key=lambda x: x[1]['margin_velocity'], reverse=True)
    total = len(sorted_items)
    a_cutoff = int(total * 0.2)
    b_cutoff = int(total * 0.5)

    result = {}
    for i, (item_id, _) in enumerate(sorted_items):
        if i < a_cutoff:
            result[item_id] = 'A'
        elif i < b_cutoff:
            result[item_id] = 'B'
        else:
            result[item_id] = 'C'

    return result


# ---------------------------------------------------------------------------
# 8. Margin velocity (#10)
# ---------------------------------------------------------------------------

def compute_margin_velocity(
    item_ids: Optional[list[int]] = None,
    period_days: int = 365,
) -> dict[int, dict]:
    """Compute margin velocity per item.

    margin_velocity = (margin_pct / 100) × annual_turns; margin_pct is the item's own
    (margin on list price at the company's cost basis, Item.margin_pct)

    Categories:
      Dead capital: >50% margin, <2 turns/year
      Volume drivers: <10% margin, >50 turns/year
      Stars: >20% margin, >20 turns/year

    Returns {item_id: {margin_pct, annual_turns, margin_velocity, category, cost_avg, sale_price}}
    """
    qs = Item.objects.filter(is_active=True)
    if item_ids:
        qs = qs.filter(id__in=item_ids)

    # Get movement counts for the period
    cutoff_ms = int((timezone.now() - timedelta(days=period_days)).timestamp() * 1000)
    issue_counts = dict(
        InventoryMovement.objects.filter(
            movement_type=InventoryMovement.MOVEMENT_ISSUE,
            dt_created__gte=cutoff_ms,
        ).values('item_id').annotate(
            total_issued=Sum('quantity')
        ).values_list('item_id', 'total_issued')
    )

    from apps.products.services.price_resolver import resolve_cost
    results = {}
    for item in qs:
        # The company's cost basis and the one margin formula (readme 105: not a second one here).
        resolved = resolve_cost(item)
        cost_avg = resolved.unit
        sale_price = resolved.list_price

        if resolved.margin_pct is None:
            continue

        margin_pct = float(resolved.margin_pct)

        # Annual turns = total issued qty / average on-hand qty
        total_issued = abs(float(issue_counts.get(item.id, 0) or 0))
        qty_on_hand = float((item.quantity or {}).get('on_hand', 0) or 0)
        annual_turns = (total_issued / qty_on_hand * (365 / period_days)) if qty_on_hand > 0 else 0

        margin_velocity = (margin_pct / 100) * annual_turns

        # Categorize
        if margin_pct > 50 and annual_turns < 2:
            category = 'dead-capital'
        elif margin_pct < 10 and annual_turns > 50:
            category = 'volume-driver'
        elif margin_pct > 20 and annual_turns > 20:
            category = 'star'
        else:
            category = 'normal'

        results[item.id] = {
            'item_ida': item.ida,
            'margin_pct': round(margin_pct, 2),
            'annual_turns': round(annual_turns, 2),
            'margin_velocity': round(margin_velocity, 4),
            'category': category,
            'cost_avg': float(cost_avg),
            'sale_price': float(sale_price),
            'qty_on_hand': qty_on_hand,
        }

    return results


# ---------------------------------------------------------------------------
# 8b. Store margin velocity on every item (metadata.health)
# ---------------------------------------------------------------------------

def update_item_margin_velocity(
    item_ids: Optional[list[int]] = None,
    period_days: int = 365,
) -> int:
    """Compute margin velocity for items and store in metadata.health.

    Called nightly by Alice. Every item gets a score so it's always visible
    in DataBrowser and available for ABC classification and reporting.

    Stored at item.metadata.health:
      margin_velocity, margin_pct, annual_turns, category, dt_computed
    """
    velocities = compute_margin_velocity(item_ids, period_days)
    updated = 0

    for item_id, data in velocities.items():
        try:
            Item.objects.filter(id=item_id).update(
                margin_velocity=Decimal(str(data['margin_velocity'])),
                margin_pct=Decimal(str(data['margin_pct'])),
                annual_turns=Decimal(str(data['annual_turns'])),
                velocity_category=data['category'],
            )
            updated += 1
        except Exception:
            continue

    return updated


# ---------------------------------------------------------------------------
# 10. Tally site buckets
# ---------------------------------------------------------------------------

def tally_site_buckets(item_id: int) -> dict[str, Decimal]:
    """Rebuild SiteInventory rollups from current layers."""
    layers = InventoryLayer.objects.filter(item_id=item_id).select_related('warehouse')
    site_totals: dict[str, Decimal] = defaultdict(Decimal)

    for layer in layers:
        remaining = layer.remaining_qty()
        if remaining > 0:
            site_code = layer.warehouse.site_code or 'DEFAULT'
            site_totals[site_code] += Decimal(str(remaining))

    # Update SiteInventory records
    for site_code, total in site_totals.items():
        si, _ = SiteInventory.objects.get_or_create(
            item_id=item_id, site_code=site_code,
            defaults={'item_ida': '', 'quantity': {}},
        )
        si.quantity = {'on_hand': float(total)}
        si.save(update_fields=['quantity'])

    # Remove stale site records
    SiteInventory.objects.filter(item_id=item_id).exclude(
        site_code__in=list(site_totals.keys())
    ).delete()

    return dict(site_totals)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_item_avg_cost(item: Item) -> Decimal:
    cost = item.cost if isinstance(item.cost, dict) else {}
    return Decimal(str(cost.get('avg', 0) or 0))


def _get_costing_method(item: Item) -> str:
    """Get costing method: item override → company setting → 'average'.

    Item.config.costing_method wins if set. Otherwise reads the company
    profile Setting (purpose='wc:company_profile') inventory.costing_method.
    Final fallback is 'average'.
    """
    config = item.config if isinstance(getattr(item, 'config', None), dict) else {}
    item_method = config.get('costing_method')
    if item_method:
        return item_method

    # Company-level default
    try:
        from apps.core.models import Setting
        company = Setting.objects.filter(purpose='wc:company_profile', is_active=True).first()
        if company and isinstance(company.config, dict):
            inv = company.config.get('inventory', {})
            if isinstance(inv, dict) and inv.get('costing_method'):
                return inv['costing_method']
    except Exception:
        pass

    return 'average'


def _create_deficit_alert(item: Item, deficit_qty: Decimal, batch_id: str, reason: str):
    """Create an Action alert when inventory goes negative (#6)."""
    try:
        from apps.core.services.door import Actor
        from apps.core.services.save import save_record
        save_record(Actor.system(source='inventory'), dict(
            action={'en': f'Negative inventory: {item.ida or item.name}'},
            description={'en': (
                f'{item.ida} went negative by {deficit_qty} units. '
                f'Reason: {reason}. Batch: {batch_id}. '
                f'Investigate: missed receipt, double-ship, or count error.'
            )},
            status='open',
            kanban_column='Backlog',
            priority=3,            # high (1 low … 4 urgent)
        ), model_key='action')
    except Exception:
        # Never blocks the stock move; said out loud (Axiom 6) — it was silently
        # failing on a field Action does not have (title) and no alert was ever made.
        logger.error('%s alert Action not created', 'negative-inventory', exc_info=True)


__all__ = [
    'create_layer', 'consume_fifo', 'consume_lifo', 'consume_by_item_method', 'give_back',
    'settle_deficit', 'fill_deficits',
    'recalc_average_cost', 'split_layer', 'transfer_layer',
    'classify_abc',
    'compute_margin_velocity', 'update_item_margin_velocity',
    'check_orphaned_events', 'tally_site_buckets',
]
