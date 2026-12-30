"""One door: every line save and every line delete writes one Pending, through this function.

Bill, 2026-09-22 (the WebClerk2 rule): "I had every save and every delete funnel through one
function. Each add or delete would trigger a dInventory record (our pending model). If a line is
deleted, it must behave just like an add, increase or decrease of inventory or cash." And:
"wcapi is intended to behave the same — one door to guard."

A line's **footprint** is what it holds of an item, as a pure function of the line as saved:

    commitment (on_qt / on_so / on_po / on_wo)  = quantity.remaining   (a quote's weighted)
    invoice                                     = on_in +active, on_hand −active
    receipt                                     = on_rc +active, on_hand +active
    a not-tracked item, or a count workorder     = nothing at all

The door writes `after − before`. An add is `before = {}`, a delete is `after = {}`, and a change
is the subtraction — which is why a delete behaves exactly like an add in reverse, with no delete
path of its own. "Before" comes from the line's loaded snapshot (Bill's WC2 collection of initial
line values), held for the whole save so every receiver reads the same one.

The delete half is a post_delete receiver, not an override of delete(): a header's CASCADE removes
its lines without ever calling Line.delete().

"After" is what the save wrote: a save that names its fields and leaves out the quantity and the item
moves nothing (BaseLineCore._held_values; Bill, Q409 and Q410).
~/Allie/readmes/assessments/2026-09-22-one-door-line-pendings.md
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

#: header model name → the bucket its lines commit
PENDING_TYPE_BUCKET: Dict[str, str] = {
    'quote': 'on_qt',
    'order': 'on_so',
    'purchase': 'on_po',
    'workorder': 'on_wo',
    'invoice': 'on_in',
    'receipt': 'on_rc',
}

BUCKETS = ('on_qt', 'on_so', 'on_po', 'on_wo', 'on_in', 'on_rc', 'on_hand')

Footprint = Tuple[Optional[int], Dict[str, float]]


def _header_model_name(header) -> str:
    return (getattr(header, 'model_name', None) or header._meta.model_name or '').lower()


def _is_tracked(item_id: Optional[int]) -> bool:
    """A not-tracked item (labor, freight) holds no stock: its lines are cost, not stock."""
    from apps.products.models import Item
    if not item_id:
        return False
    item = Item.objects.filter(pk=item_id).only('id', 'flags').first()
    return item is not None and not item.is_not_tracked


def no_warehouse_message(line) -> str:
    item = line.item if isinstance(line.item, dict) else {}
    return (f"Line {line.line_number or line.pk} ({item.get('ida_item') or item.get('description') or 'no item'}) "
            f"has no warehouse. Pick the one its goods land in, then save.")


def require_warehouse(line) -> None:
    """A line added to a receipt says where its goods land before it is saved (Bill, 2026-12-20,
    Q413). The screen offers the warehouse of the receipt's other lines when they name one; here
    none is guessed. An item that holds no stock lands nowhere."""
    from apps.core.services.door import Refused
    from apps.transactions.models.base_line_model import line_item_id
    if not line.warehouse_id and _is_tracked(line_item_id(line)):
        raise Refused(400, 'line_warehouse_required', no_warehouse_message(line))


def footprint(item_id: Optional[int], quantity: Dict[str, Any], header, line=None,
              tracked: Optional[bool] = None) -> Footprint:
    """What a line with these values holds of this item. Values, not the line object, so the
    same function reads the loaded snapshot and the instance being saved. ``tracked``: whether the
    item holds stock, from a caller that reads every line and has asked once; else it is read here."""
    from apps.transactions.models.base_line_model import forecast_probability

    empty: Dict[str, float] = {}
    if not item_id or header is None:
        return item_id, empty

    bucket = PENDING_TYPE_BUCKET.get(_header_model_name(header))
    if bucket is None or not (_is_tracked(item_id) if tracked is None else tracked):
        return item_id, empty

    if _header_model_name(header) == 'workorder' and getattr(header, 'kind', '') == 'count':
        # A correction (plan §16b; supersedes 2026-09-20's "commits nothing"): a count line
        # holds the variance against the book taken when it was first saved (staged, set by
        # the line, never the caller); an adjust line holds its change. Each save's Pending is
        # the difference, so a re-count posts only what moved.
        line_type = getattr(line, 'line_type', None) if line is not None else None
        if was_undone(line):
            return item_id, empty
        active = float(quantity.get('active') or 0)
        if line_type == 'count':
            held = round(active - float(quantity.get('staged') or 0), 6)
        elif line_type == 'adjust':
            held = active
        else:
            return item_id, empty
        return item_id, ({'on_hand': held} if held else empty)

    if (_header_model_name(header) == 'workorder' and line is not None
            and getattr(line, 'line_type', None) in ('consume', 'scrap')):
        # A part a build uses commits nothing: a plan holds nothing, and its stock moves only at
        # Complete (workorder plan, Fable #1). Only the build line commits on_wo.
        return item_id, empty

    active = float(quantity.get('active') or 0)
    remaining = quantity.get('remaining')
    remaining = active if remaining is None else float(remaining)

    held: Dict[str, float] = {}
    if bucket == 'on_in':                       # an invoice issues goods
        held['on_in'] = active
        held['on_hand'] = -active
    elif bucket == 'on_rc':                     # a receipt puts them on the shelf
        held['on_rc'] = active
        held['on_hand'] = active
        # on_po is NOT released here: receiving drops the purchase line's remaining, and that
        # line's own door releases its commitment. Claiming it here released it twice.
    else:                                       # a commitment follows what is left to fill
        weight = forecast_probability(header) if bucket == 'on_qt' else 1.0
        held[bucket] = remaining * weight

    return item_id, {k: v for k, v in held.items() if v}


def _snapshot_footprint(line, header) -> Footprint:
    """The line as it was loaded. No snapshot (a new line, or one built in memory) holds nothing."""
    loaded = getattr(line, '_loaded', None)
    if not loaded:
        return None, {}
    return footprint(loaded['item_id'],
                     {'active': loaded['active'], 'remaining': loaded['remaining'],
                      'staged': loaded.get('staged')},
                     header, line)


def _current_footprint(line) -> Footprint:
    held = line._held_values()
    return footprint(held['item_id'], held, line.parent, line)


def _difference(before: Dict[str, float], after: Dict[str, float]) -> Dict[str, float]:
    return {b: round(after.get(b, 0.0) - before.get(b, 0.0), 6)
            for b in BUCKETS
            if round(after.get(b, 0.0) - before.get(b, 0.0), 6)}


#: lines that keep an events[] — one event per Pending applied to them (plan §16c/§16d);
#: a workorder line's commitment Pendings carry none (its events are its completions)
EVENT_LINES = ('invoiceline', 'receiptline')
CORRECTION_TYPES = ('count', 'adjust')
PRODUCTION_TYPES = ('build', 'consume', 'scrap')


def was_undone(line) -> bool:
    """Its workorder ended and what this line moved went back (services/ended.py): it holds nothing, and may be deleted."""
    from apps.transactions.services.ended import UNDONE
    return any(isinstance(e, dict) and e.get('kind') == UNDONE for e in (getattr(line, 'events', None) or []))


def is_correction(line) -> bool:
    """A count or adjust line of a count workorder: stock corrected through the door (§16b)."""
    header = getattr(line, 'parent', None)
    return (line._meta.model_name == 'workorderline' and header is not None
            and getattr(header, 'kind', '') == 'count'
            and getattr(line, 'line_type', None) in CORRECTION_TYPES)


def _reason(line) -> str:
    """An adjust line's reason: the newest comments.process entry (Bill, 2026-09-26)."""
    comments = line.comments if isinstance(getattr(line, 'comments', None), dict) else {}
    entries = [e for e in (comments.get('process') or []) if isinstance(e, dict) and (e.get('mgs') or '').strip()]
    return entries[-1]['mgs'].strip() if entries else ''


def _by(line):
    actor = getattr(line, '_actor', None)
    if actor is None:
        return None
    user = getattr(actor, 'user', None)
    return getattr(user, 'pk', None) or f"{actor.kind}:{getattr(actor, 'source', '')}"


def _write(line, item_id: int, deltas: Dict[str, float], *, reason: str, layer=None,
           event_extra: Optional[Dict[str, Any]] = None):
    """Write one Pending for this line's change and return it (it applies on save unless a row
    is locked; a caller that needs it applied checks ``is_processed()``)."""
    import time
    import uuid
    from apps.core.models import Pending

    changes: Dict[str, Any] = {'item_id': item_id, 'reason': reason, **deltas}
    if layer:
        changes['layer'] = layer
    config = {'line_id': line.pk, 'line_model': line._meta.model_name,
              'source_type': _header_model_name(line.parent) if line.parent else '',
              'source_id': getattr(line.parent, 'pk', None)}
    # What the line's own quantity was and is (Bill, 2026-11-30: looking at the Pending for
    # order~complete, "The quantity change is not visible"). changes holds what the item is to
    # move; this is the line edit that caused it. Read by people; no applier reads it.
    was = getattr(line, '_loaded', None)
    now = line.quantity if isinstance(line.quantity, dict) else {}
    after = {k: now.get(k) for k in ('active', 'remaining', 'cancel') if now.get(k) is not None}
    config['line_quantity'] = {
        'before': {'active': was.get('active'), 'remaining': was.get('remaining')} if was else None,
        'after': after}
    event = None
    if line._meta.model_name in EVENT_LINES and deltas.get('on_hand'):
        # The applier appends this to the line's events[] in the apply that moves the stock,
        # with what the layers gave (consumed) filled in there.
        event = {'id': uuid.uuid4().hex, 'kind': reason, 'dt': int(time.time() * 1000),
                 'by': _by(line), 'qty': deltas['on_hand']}
    elif (getattr(line, 'line_type', None) in (*PRODUCTION_TYPES, 'restate') and line._meta.model_name == 'workorderline'
          and ('on_hand' in deltas or event_extra is not None)):
        # Only Complete's stock moves are events; the build line's on_wo commitment is not.
        # A build's line at Complete: its event is what it made or used (qty signed) and, filled in
        # by the applier, what the layers gave or took.
        event = {'id': uuid.uuid4().hex, 'kind': line.line_type, 'dt': int(time.time() * 1000),
                 'by': _by(line), 'qty': deltas.get('on_hand', 0.0)}
    elif is_correction(line):
        # The count's evidence, even when nothing moved (a zero variance proves the count).
        quantity = line.quantity if isinstance(line.quantity, dict) else {}
        physical = line.physical if isinstance(getattr(line, 'physical', None), dict) else {}
        event = {'id': uuid.uuid4().hex, 'kind': line.line_type, 'dt': int(time.time() * 1000),
                 'by': _by(line), 'qty': deltas.get('on_hand', 0.0), 'reason': _reason(line),
                 'warehouse_id': _warehouse_of(line, line.parent), 'layer_id': physical.get('layer_id')}
        if line.line_type == 'count':
            event.update(book=float(quantity.get('staged') or 0), counted=float(quantity.get('active') or 0))
            event['variance'] = round(event['counted'] - event['book'], 6)
    if event:
        event.update(event_extra or {})
        config['event'] = event
    return Pending.objects.create(
        model_name='item',
        record_id=str(item_id),
        purpose='inventory-line-add',
        name=f"{line._meta.model_name} {line.pk}: {reason}"[:120],
        changes=changes,
        config=config,
    )


def stock_waiting(header) -> list:
    """What the person who saved this document's lines is told of its stock changes that did not apply
    (the item was locked by another save). They are not lost, and on hand is not right until they do."""
    from apps.core.models import Pending
    from apps.core.models.pending import INVENTORY_PURPOSES
    ids = {int(i) for i in Pending.objects.filter(
        model_name='item', purpose__in=INVENTORY_PURPOSES, dt_processed=0,
        config__source_type=header._meta.model_name, config__source_id=header.pk).values_list('record_id', flat=True)}
    if not ids:
        return []
    from apps.products.models import Item
    names = ', '.join(ida or f'item {pk}' for pk, ida in Item.objects.filter(pk__in=ids).order_by('pk').values_list('pk', 'ida'))
    return [f'Saved, but the stock change is waiting for {names}: another save holds the item. It applies by '
            'itself when the item is free; until then its quantities do not show this change.']


def _warehouse_of(line, header) -> Optional[int]:
    """Where a line's goods leave or land. The warehouse feature is set aside until the joint
    review (Bill, 2026-09-26; action 31277, due 2026-12-26): stock runs as one warehouse, so this
    names none and sales consume from any layer. The fields stay (physical.warehouse_id,
    shipping.warehouse_id); nothing reads them until the review decides what they mean."""
    return None


def _stock_warehouse(line) -> int:
    """Where stock that arrives on a line lands (a return, found stock): the default warehouse,
    the first active one, while the warehouse feature is set aside."""
    from apps.core.services.door import Refused
    from apps.products.models.warehouse import Warehouse
    warehouse_id = Warehouse.objects.filter(is_active=True).order_by('id').values_list('id', flat=True).first()
    if warehouse_id is None:
        raise Refused(400, 'no_warehouse', 'Stock has nowhere to land: add a warehouse first.',
                      {'line_id': line.pk})
    return warehouse_id


def credited_lines(line) -> list:
    """The ids of the invoice lines a credit memo's line credits: the sale the goods come back from (Q884).

    A memo made by Workflow, Clone on an invoice names the line it is the copy of (refs.cloned_from.invoice_line_id,
    record_clone). A memo made from the order (To Invoice again, the quantity made negative) is for an order line:
    it credits that order line's other invoice lines. Only lines of the same item. A memo that names neither is
    bare: [] (its goods come back at the item's average cost)."""
    from apps.transactions.models.base_line_model import line_item_id
    InvoiceLine = type(line)
    refs = line.refs if isinstance(line.refs, dict) else {}
    copied = (refs.get('cloned_from') or {}).get('invoice_line_id') if isinstance(refs.get('cloned_from'), dict) else None
    if copied:
        sold = InvoiceLine.objects.filter(pk=copied).exclude(pk=line.pk)
    elif line.parent_line_id:
        sold = InvoiceLine.objects.filter(parent_line_id=line.parent_line_id).exclude(invoice_id=line.invoice_id)
    else:
        return []
    item_id = line_item_id(line)
    return [other.pk for other in sold.order_by('pk') if line_item_id(other) == item_id]


def _invoice_layer_specs(line, header, before_active: float, after_active: float) -> list:
    """What an invoice line's change does to the layers (plan §16d), in the order to apply.

    A positive line sells: more consumes by the item's costing method, less gives back to the
    layers this line consumed. A negative line is a return: it lands in a layer of its own at
    the item's average cost, and a smaller return takes that layer back down. A line crossing
    zero does both. A return that credits invoice lines (credited_lines) names them, and comes
    back at the cost they took the goods out at (Bill, 2026-12-30, Q884).
    """
    specs = []
    # What this line has had done to its layers so far, carried with a give-back: a deleted
    # line is gone before its Pending applies, so the applier cannot read it then.
    history = [e['consumed'] for e in (getattr(line, 'events', None) or [])
               if isinstance(e, dict) and isinstance(e.get('consumed'), dict)]
    sold = round(max(after_active, 0) - max(before_active, 0), 6)
    if sold > 0:
        specs.append({'consume': sold, 'warehouse_id': _warehouse_of(line, header)})
    elif sold < 0:
        specs.append({'give_back': -sold, 'history': history})
    returned = round(max(-after_active, 0) - max(-before_active, 0), 6)
    if returned > 0:
        specs.append({'return': returned, 'warehouse_id': _stock_warehouse(line), 'credits': credited_lines(line)})
    elif returned < 0:
        specs.append({'return_shrink': -returned, 'history': history})
    return specs


def _correction_layer_specs(line, header, before: float, after: float) -> list:
    """What a count/adjust line's change does to the layers: found stock lands in a layer of the
    line's own at the line's unit cost (a zero became the item's average as the line saved, Q560, Q797);
    missing stock comes off the layer the line names, else by the item's costing method. Less found shrinks the line's own layer; less
    missing gives back to the layers it took."""
    history = [e['consumed'] for e in (getattr(line, 'events', None) or [])
               if isinstance(e, dict) and isinstance(e.get('consumed'), dict)]
    physical = line.physical if isinstance(getattr(line, 'physical', None), dict) else {}
    specs = []
    found = round(max(after, 0) - max(before, 0), 6)
    if found > 0:
        warehouse_id = _stock_warehouse(line)
        cost = line.cost if isinstance(getattr(line, 'cost', None), dict) else {}
        specs.append({'found': found, 'warehouse_id': warehouse_id,
                      'unit_cost': float(cost.get('unit') or 0)})
    elif found < 0:
        specs.append({'found_shrink': -found, 'history': history})
    missing = round(max(-after, 0) - max(-before, 0), 6)
    if missing > 0:
        specs.append({'consume': missing, 'warehouse_id': _warehouse_of(line, header),
                      'layer_id': physical.get('layer_id')})
    elif missing < 0:
        specs.append({'give_back': -missing, 'history': history})
    return specs


def _refuse_correction(line, *, deleted: bool) -> None:
    """What a correction line may not be (plan §16b/§16c)."""
    from apps.core.services.door import Refused
    header = line.parent
    if header is None or _header_model_name(header) != 'workorder' or getattr(header, 'kind', '') != 'count':
        return
    from apps.transactions.services import inventory_adjustment
    if not deleted and getattr(line, '_loaded', None) is None:
        inventory_adjustment.refuse_mixed(line)
    if getattr(line, 'line_type', None) == inventory_adjustment.RESTATE:
        return inventory_adjustment.refuse_line(line, deleted=deleted)
    if deleted:
        if is_correction(line) and any(isinstance(e, dict) for e in (line.events or [])) and not was_undone(line):
            raise Refused(409, 'count_recorded',
                          f"Line {line.pk} has moved stock and is the record of it; it cannot be deleted. "
                          "Count again, or add an adjust line with its reason.", {'line_id': line.pk})
        return
    if getattr(line, 'line_type', None) not in CORRECTION_TYPES:
        raise Refused(400, 'count_line_type',
                      "A count workorder's lines are line_type 'count' (what was counted), "
                      "'adjust' (a change, with its reason in comments.process) or 'restate' (what the item should be).", {'line_id': line.pk})
    from apps.transactions.models.base_line_model import line_item_id
    if not _is_tracked(line_item_id(line)):
        raise Refused(400, 'item_not_tracked', 'This item holds no stock (not tracked); it cannot be counted.',
                      {'line_id': line.pk})
    if line.line_type == 'adjust' and not _reason(line):
        raise Refused(400, 'reason_required',
                      'An adjust line needs its reason: add a comments.process entry saying why.',
                      {'line_id': line.pk})
    if hasattr(line, '_actor') and line._actor is None:
        raise Refused(403, 'counter_required', 'A correction needs the person responsible; sign in.',
                      {'line_id': line.pk})


def _refuse_production(line, *, deleted: bool) -> None:
    """A completed build is the record of what was made: its lines do not change (workorder
    plan, Fable #7). The applier's own event save changes nothing and passes."""
    from apps.core.services.door import Refused
    from apps.transactions.models.base_line_model import line_item_id
    header = line.parent
    if (header is None or _header_model_name(header) != 'workorder'
            or getattr(header, 'kind', '') == 'count'
            or getattr(line, 'line_type', None) not in PRODUCTION_TYPES):
        return
    done = (getattr(header, 'status', '') == 'complete'
            or any(isinstance(e, dict) for e in (getattr(line, 'events', None) or [])))
    if not done or (deleted and was_undone(line)):
        return
    loaded = getattr(line, '_loaded', None) or {}
    quantity = line.quantity if isinstance(line.quantity, dict) else {}
    changed = (deleted or 'active' not in loaded
               or round(float(quantity.get('active') or 0) - loaded['active'], 6)
               or loaded.get('item_id') != line_item_id(line))
    if changed:
        raise Refused(409, 'workorder_complete',
                      "This workorder is complete and is the record of what was made; its lines do not "
                      "change. To correct the stock or its value, make an inventory adjustment (a count workorder).", {'line_id': line.pk})


def _refuse_full_bom_edit(line, *, deleted: bool) -> None:
    """A workorder expanded by full BOM changes only through its commands (expand, complete);
    a normal edit of its lines is refused. The applier's own event save changes nothing."""
    from apps.core.services.door import Refused
    from apps.transactions.models.base_line_model import line_item_id
    header = line.parent
    if (getattr(line, '_by_command', False) or header is None
            or _header_model_name(header) != 'workorder' or getattr(header, 'kind', '') == 'count'):
        return
    from apps.transactions.services.workorder_bom import is_full_bom_locked
    if not is_full_bom_locked(header.pk):
        return
    loaded = getattr(line, '_loaded', None) or {}
    quantity = line.quantity if isinstance(line.quantity, dict) else {}
    changed = (deleted or 'active' not in loaded
               or round(float(quantity.get('active') or 0) - loaded['active'], 6)
               or loaded.get('item_id') != line_item_id(line))
    if changed:
        raise Refused(409, 'full_bom_locked',
                      "This build was expanded from the full BOM, so its lines follow the BOM: change "
                      "the BOM and expand again, or expand one level to edit lines by hand.",
                      {'line_id': line.pk})


def post_line_change(line, *, deleted: bool = False) -> None:
    """The one door. Called from the line's save and from its post_delete receiver."""
    from apps.transactions.services.line_manage import _receipt_layer

    _refuse_correction(line, deleted=deleted)
    _refuse_production(line, deleted=deleted)
    _refuse_full_bom_edit(line, deleted=deleted)
    header = line.parent
    before_item, before = _snapshot_footprint(line, header)
    if deleted:
        after_item, after = before_item, {}
    else:
        after_item, after = _current_footprint(line)

    is_invoice = _header_model_name(header) == 'invoice' if header is not None else False
    loaded = getattr(line, '_loaded', None) or {}
    before_active = float(loaded.get('active') or 0) if before else 0.0
    after_active = 0.0 if deleted else line._held_values()['active']

    if before_item and after_item and before_item != after_item:
        # The item changed: the old one gives back everything, the new one takes what it holds.
        # A receipt's old layer comes down by its own id; the new item gets a layer of its own.
        is_receipt = _header_model_name(header) == 'receipt'
        old_layer = getattr(line, 'inventory_layer_id', None)
        if before:
            layer = (_invoice_layer_specs(line, header, before_active, 0.0) if is_invoice
                     else {'layer_id': old_layer} if is_receipt and old_layer else None)
            _write(line, before_item, _difference(before, {}), reason='item changed away', layer=layer)
        if after:
            layer = (_invoice_layer_specs(line, header, 0.0, after_active) if is_invoice
                     else _receipt_layer(line, header, create=True) if is_receipt else None)
            _write(line, after_item, _difference({}, after), reason='item changed to', layer=layer)
        return

    item_id = after_item or before_item
    deltas = _difference(before, after)
    correction = is_correction(line)
    if correction and deltas and not deleted:
        from apps.core.services.door import Refused
        from apps.transactions.services.ended import is_ended
        if is_ended(header):
            raise Refused(409, 'workorder_ended', f'No stock was changed: this workorder is {header.status}. Make a new count workorder.',
                          {'line_id': line.pk})
    if correction and item_id and not deltas and not deleted and getattr(line, '_loaded', None) is None:
        # A first count that matches the book still leaves its record: the count happened.
        # Only a line never saved before (no loaded snapshot) — the applier's own event save
        # re-saves the line, and a zero variance has no footprint then either (§16a.2).
        _write(line, item_id, {}, reason=line.line_type)
        return
    if header is not None and _header_model_name(header) == 'receipt':
        # Any change to a receipt's line can move every line's landed cost (its unit, its pinned
        # share, the quantity a share is divided by, a line that left). Once the totals are
        # computed the receipt's layers are brought to them (Bill, 2026-11-25).
        reconcile_receipt_layers(header)
    if not item_id or not deltas:
        return
    layer = None
    if correction and deltas.get('on_hand'):
        layer = _correction_layer_specs(line, header, before.get('on_hand', 0.0), after.get('on_hand', 0.0))
    elif is_invoice and deltas.get('on_hand'):
        layer = _invoice_layer_specs(line, header, before_active, after_active)
    elif _header_model_name(header) == 'receipt' and deltas.get('on_hand'):
        # Received goods move a layer with them; a new line creates it, a change or a delete
        # moves the one the line already has.
        layer = _receipt_layer(line, header, create=not getattr(line, 'inventory_layer_id', None))

    # 'line added' only for a line never saved before (no loaded snapshot). A saved line whose
    # footprint was empty — a parent reopened by a cut child, remaining 0 → 5 — is a change
    # (FAULT 20261109T193641).
    never_saved = getattr(line, '_loaded', None) is None
    reason = (line.line_type if correction and not deleted
              else 'line deleted' if deleted else ('line added' if never_saved else 'line changed'))
    if _header_model_name(header) == 'receipt' and isinstance(layer, dict) and layer.get('create'):
        _write_after_totals(line, header, item_id, deltas, reason=reason, layer=layer)
        return
    _write(line, item_id, deltas, reason=reason, layer=layer)


def reconcile_receipt_layers(receipt) -> None:
    """A received line's layer is carried at the line's landed cost: the discounted unit plus its
    share of the receipt's charges. Bill, 2026-11-25: "Users should be able to change the cost.
    They are responsible." — so until the receipt is journalized, a changed unit cost, charge,
    basis or pinned share re-costs the layers it moves. One rule, done once per unit of work after
    the totals: each received line whose layer differs from its computed landed cost gets a
    Pending 'cost changed', and the applier (Pending._recost_received_layer) changes the layer.
    Outside a unit it happens now."""
    from apps.core.services import unit_of_work as uow
    from apps.transactions.services.pricing.totals_compute import (
        LANDED_COMPONENTS, landed_layer_cost, recalculate_totals)

    receipt_id = receipt.pk
    if not receipt_id:
        return

    def work():
        from apps.transactions.models import Receipt, ReceiptLine
        from apps.transactions.models.base_line_model import line_item_id
        if not Receipt.objects.filter(pk=receipt_id, dt_journaled=0).exists():
            return                      # gone, or journalized: its layers stand
        recalculate_totals(receipt_id, 'receipt')
        lines = ReceiptLine.objects.select_related('inventory_layer').filter(
            receipt_id=receipt_id, inventory_layer__isnull=False)
        for line in lines:
            landed = landed_layer_cost(line.totals, (line.quantity or {}).get('active'))
            item_id = line_item_id(line)
            if not landed or not item_id:
                continue
            held = line.inventory_layer.cost or {}
            if all(round(float(held.get(k) or 0), 4) == round(float(landed.get(k) or 0), 4)
                   for k in ('unit_po', *LANDED_COMPONENTS)):
                continue
            # Its stock is no longer in the layer it made: an adjustment gave it a new cost (Bill, Q862: no re-cost after that).
            # Re-costing the empty layer would post the receipt at one cost and leave the stock at another.
            from apps.core.services.door import Refused
            from apps.transactions.services.inventory_adjustment import gave_new_cost
            restated = gave_new_cost(line)
            if restated:
                raise Refused(409, 'cost_restated', f'Not saved, and nothing was changed. Receipt {receipt.ida or receipt_id}, line '
                              f'{line.line_number or line.pk}: its cost cannot be changed, because {restated}',
                              {'line_id': line.pk, 'receipt_id': receipt_id})
            _write(line, item_id, {}, reason='cost changed',
                   layer={'layer_id': line.inventory_layer_id, 'line_id': line.pk, 'recost': True})

    if not uow.defer(('receipt_layers', receipt_id), work):
        work()


def _write_after_totals(line, header, item_id: int, deltas: Dict[str, float], *, reason: str, layer) -> None:
    """A receipt line's layer is born at its landed cost: the discounted unit plus its share of the
    receipt's charges, which the totals engine allocates across all the receipt's lines (Bill,
    2026-11-11, R1). A line's post_save comes before the totals, which the unit of work computes
    once the whole document is saved, so the stock write waits for them: the receipt's totals are
    computed, then the Pending is written and its applier reads the line's landed cost
    (Pending.apply, the one place a layer's cost is read). Outside a unit it happens now."""
    import uuid
    from apps.core.services import unit_of_work as uow
    from apps.transactions.services.pricing.totals_compute import recalculate_totals

    def work():
        recalculate_totals(header.pk, 'receipt')
        _write(line, item_id, deltas, reason=reason, layer=layer)

    if not uow.defer(('receipt_stock', line.pk, uuid.uuid4().hex), work):
        work()
