"""Packing: which goods are in which box, and the invoice they are on.

A box is an entry of ``shipping.packages`` (common/schemas ShippingPackage; WC2's LoadTag, its
items WC2's LoadItem). Closing a box invoices it (Bill, 2026-12-26, Q727: "Packing the box creates
the invoice. It is up to the users to properly ship the invoice"): it goes on the order's open
packing invoice, made if there is none, and that invoice always holds what its boxes hold
(fulfillment_ship.invoice_boxes). Undoing a box takes its goods off again, until the invoice is
journalized, paid or locked.

A box is on one document. One on the order is packed and on no invoice: its invoice was deleted, or
it was packed before closing a box invoiced it. The next box closed takes it along, or
{waiting: true} invoices it alone.

Hours are not goods: To Invoice bills them, from the approved time (time_billing.py). A line that
sells hours is in no box.

The bench is where a mistake is cheap, so it is refused there: more than the line has left, a
line of another order, a box whose weight does not fit its goods. The weight is typed; a person
may confirm it as it is, and the box keeps that it was confirmed.
"""
from __future__ import annotations

import copy
import time
from typing import Any, Dict, List, Optional

from apps.core.services.door import Refused

#: Box weights are in pounds, as the carriers ask for them.
LB_PER_KG = 1 / 0.45359237
#: How far a typed weight may be from the goods' own, in percent, and how much of a box may be
#: carton and filling. Company Profile shipping.pack_check {weight_percent, tare_percent} changes them.
WEIGHT_PERCENT, TARE_PERCENT = 3.0, 25.0
EPSILON = 1e-6
#: What goods are packed in. A pallet holds boxes and is made by {pallet: [ids]}.
BOX_TYPES = ('box', 'envelope', 'tube')


def _refuse(code: str, message: str, status: int = 409):
    """The sentence holds the figures: the bench shows it as it is, and details would be added to it."""
    raise Refused(status, code, message)


def _number(value, what: str) -> float:
    try:
        number = float(value or 0)
    except (TypeError, ValueError):
        number = -1.0
    if number < 0 or number != number or number == float('inf'):
        _refuse('not_a_quantity', f'{what} must be a number, zero or more. You sent {value!r}.', status=400)
    return number


def boxes_of(document) -> List[dict]:
    """The boxes on an invoice, or on an order (packed and on no invoice)."""
    return [b for b in ((getattr(document, 'shipping', None) or {}).get('packages') or []) if isinstance(b, dict)]


def quantities_in(boxes: List[dict]) -> Dict[int, float]:
    """{order line id: quantity} in these boxes."""
    out: Dict[int, float] = {}
    for box in boxes:
        for row in box.get('items') or []:
            if row.get('line_id'):
                out[int(row['line_id'])] = round(out.get(int(row['line_id']), 0) + float(row.get('quantity') or 0), 6)
    return out


def shipments_of(order):
    """The order's invoices that carry boxes, oldest first."""
    from apps.transactions.models import Invoice
    return [i for i in Invoice.objects.filter(parent_model='order', parent_id=order.pk).order_by('pk') if boxes_of(i)]


def closed_why(invoice) -> str:
    """Why the boxes on this invoice can no longer change, in words; '' while they can."""
    from apps.transactions.services.cash.cash_pending import _committed
    from apps.transactions.services.document_lock import lock_of
    if getattr(invoice, 'dt_journaled', 0):
        return 'is journalized'
    if _committed(invoice_id=invoice.pk):
        return 'has a payment applied'
    return 'is locked' if lock_of(invoice) else ''


def open_invoice(order):
    """The invoice the next box goes on: the order's newest with boxes, unless it is closed or has
    left (it is marked shipped)."""
    last = (shipments_of(order) or [None])[-1]
    if last is None or closed_why(last) or last.shipping.get('dt_shipped') or last.shipping.get('status') in ('shipped', 'delivered'):
        return None
    return last


def left_to_pack(line, packed: Dict[int, float]) -> float:
    """What the line has left to invoice less what is already in a box. A return is not packed."""
    remaining = float((line.quantity or {}).get('remaining') or 0)
    return max(0.0, round(remaining - packed.get(line.pk, 0), 6))


def keep_boxes(document, boxes: List[dict]) -> None:
    document.shipping = {**(document.shipping or {}), 'packages': boxes, 'package_count': len(
        [b for b in boxes if b.get('type') != 'pallet'])}
    document.save(update_fields=['shipping', 'dt_modified', 'version'])


# ── what a line weighs and how it is packed ───────────────────────────

def unit_weight(line) -> Optional[float]:
    """One unit in pounds: the line's own physical.weight, else its item's prefs.shipping.weight,
    each {value, unit}. None when neither says it in a unit we know: the screen shows the line
    without a weight, and its box's weight is not checked."""
    from types import SimpleNamespace
    from django.core.exceptions import ValidationError
    from apps.transactions.services.pricing.totals_compute import _unit_weight_kg
    of_item = (((line.item_fk.prefs or {}).get('shipping') or {}).get('weight')) if line.item_fk else None
    for source in (line, SimpleNamespace(physical={'weight': of_item}, line_number=line.line_number)):
        try:
            kg = _unit_weight_kg(source)
        except ValidationError:                 # a unit that is not a weight
            continue
        if kg is not None:
            return float(kg) * LB_PER_KG
    return None


def carton_quantity(line) -> float:
    return float(line.item_fk.pack_info()['qty']) if line.item_fk else 1.0


def _name(line) -> str:
    item = line.item if isinstance(line.item, dict) else {}
    return str(item.get('ida_item') or item.get('ida') or item.get('description') or f'line {line.line_number}')


def _limits() -> tuple:
    from apps.core.models import Setting
    profile = Setting.objects.filter(purpose='wc:company_profile', is_active=True).first()
    check = (((profile.config or {}).get('shipping') or {}).get('pack_check') or {}) if profile else {}
    return (float(check.get('weight_percent', WEIGHT_PERCENT)), float(check.get('tare_percent', TARE_PERCENT)))


def _check_weight(label: str, weight: float, product: Optional[float], confirmed: bool) -> bool:
    """True when a person confirmed a weight that does not fit; refuses one that nobody confirmed.

    Lighter than its goods: something is missing. Far heavier: something is in it that should not
    be. The carton itself is what is left over, up to its share of the box (WC2 tare limit)."""
    if not product:
        return False
    percent, tare_percent = _limits()
    lowest = product * (1 - percent / 100)
    highest = product * (1 + percent / 100) / (1 - min(tare_percent, 95) / 100)
    if lowest <= weight <= highest:
        return False
    if confirmed:
        return True
    why = ('lighter than its goods: is something missing?' if weight < lowest else
           'heavier than its goods and a carton: is something extra in it, or is it two boxes?')
    _refuse('weight_differs', f'{label} weighs {weight:g} lb and its goods come to {product:g} lb. It is {why} '
            f'Check the box, or confirm the weight as it is.')


# ── packing ───────────────────────────────────────────────────────────

def _next_id(order) -> int:
    ids = [b.get('id') for doc in (order, *shipments_of(order)) for b in boxes_of(doc)]
    return max([int(i) for i in ids if str(i).isdigit()] or [0]) + 1


def _lines_by_id(order) -> Dict[int, Any]:
    """The order's lines that can be packed: all but its hours."""
    from apps.transactions.services.time_billing import sells_hours
    return {line.pk: line for line in order.lines.select_related('item_fk').order_by('line_number', 'pk')
            if not sells_hours(line.item_fk)}


def _refuse_hours(order, **which) -> None:
    """Refuse a line of this order that ``_lines_by_id`` leaves out, for what it is."""
    line = order.lines.select_related('item_fk').filter(**which).first()
    if line is not None and line.pk not in _lines_by_id(order):
        _refuse('sold_by_the_hour', f'{_name(line)} is sold by the hour, so it is not packed. '
                'To Invoice on the order bills its approved hours.')


def _box(box_id: int, rows: List[tuple], sent: dict, confirm_weight: bool) -> dict:
    """One box of (line, quantity) rows, with its weight checked."""
    from common.schemas.transaction_envelopes import ShippingPackage
    kind = str(sent.get('type') or 'box')
    if kind not in (BOX_TYPES if rows else ('pallet',)):
        _refuse('not_a_box_type', f'Goods are packed in a {", ".join(BOX_TYPES)}; you sent {kind!r}. '
                f'For a pallet, pack the boxes first and then put them on it.', status=400)
    items, product, known = [], 0.0, True
    for line, quantity in rows:
        each = unit_weight(line)
        known = known and each is not None
        product += (each or 0) * quantity
        items.append({'line_id': line.pk, 'item_id': line.item_fk_id, 'description': _name(line),
                      'quantity': quantity, 'weight': round((each or 0) * quantity, 3)})
    weight = _number(sent.get('weight'), 'weight')
    confirmed = bool(weight) and _check_weight(f'Box {box_id}', weight, product if known else None, confirm_weight)
    return ShippingPackage(
        id=str(box_id), type=kind, items=items, dt_packed=int(time.time() * 1000),
        weight=weight or (round(product, 3) if known else 0.0), goods_weight=round(product, 3) if known else 0.0,
        weighed=bool(weight), weight_confirmed=confirmed, tracking=str(sent.get('tracking') or '').strip(),
        declared_value=_number(sent.get('declared_value'), 'declared_value'),
        **{side: _number(sent.get(side), side) for side in ('length', 'width', 'height')}).model_dump()


def _rows(order, lines, packed: Dict[int, float], sent_items) -> List[tuple]:
    """The box's rows, each line once; ``packed`` is raised as they are taken."""
    wanted: Dict[int, float] = {}
    for row in sent_items if isinstance(sent_items, list) else []:
        line_id = row.get('line_id') if isinstance(row, dict) else None
        if not str(line_id).isdigit() or int(line_id) not in lines:
            if str(line_id).isdigit():
                _refuse_hours(order, pk=int(line_id))
            _refuse('not_on_order', f'Line {line_id} is not on order {order.ida or order.pk}. Nothing was packed.', status=400)
        wanted[int(line_id)] = wanted.get(int(line_id), 0) + _number(row.get('quantity'), 'quantity')
    rows = []
    for line_id, quantity in wanted.items():
        if not quantity:
            continue
        line, left = lines[line_id], left_to_pack(lines[line_id], packed)
        if quantity > left + EPSILON:
            _refuse('more_than_left', f'{_name(line)}: {quantity:g} to pack and {left:g} left on order '
                    f'{order.ida or order.pk}. Nothing was packed. To ship more, raise the ordered quantity first.'
                    if left else f'{_name(line)} is fully packed or shipped on order {order.ida or order.pk}. '
                    f'Nothing was packed.')
        packed[line_id] = packed.get(line_id, 0) + quantity
        rows.append((line, quantity))
    if not rows:
        _refuse('empty_box', 'There is nothing in the box. Add a line and a quantity.', status=400)
    return rows


def pack(order, data: dict, actor) -> Dict[str, Any]:
    """Pack one box, full cartons of an item, or boxes onto a pallet, and invoice them.

    {items: [{line_id, quantity}], weight?, length?, width?, height?, tracking?, declared_value?,
     type?, confirm_weight?}                      one box
    {cartons: {item_id, quantity}, weight?, ...}  as many full cartons as the quantity makes, over
                                                  every line of that item; weight is of one carton
    {pallet: [box ids], weight?}                  those boxes on a pallet
    {waiting: true}                               invoice the boxes that are on no invoice
    """
    data = data or {}
    asked = [key for key in ('items', 'cartons', 'pallet', 'waiting') if data.get(key)]
    if len(asked) != 1:
        _refuse('nothing_to_pack', 'Say what to pack: items for one box, cartons of an item, or boxes for a pallet.',
                status=400)
    invoice, waiting = open_invoice(order), copy.deepcopy(boxes_of(order))
    boxes = (copy.deepcopy(boxes_of(invoice)) if invoice else []) + waiting
    confirm = data.get('confirm_weight') is True
    number, made, left_over = _next_id(order), [], 0.0
    if asked == ['waiting']:
        if not waiting:
            _refuse('nothing_waiting', f'Every box of order {order.ida or order.pk} is on an invoice.')
        made, boxes = waiting, boxes[:-len(waiting)]
    elif asked == ['pallet']:
        made.append(_pallet(order, boxes, number, data, confirm))
    else:
        lines, packed = _lines_by_id(order), quantities_in(waiting)     # the invoiced are off remaining
        if asked == ['items']:
            made.append(_box(number, _rows(order, lines, packed, data['items']), data, confirm))
        else:
            contents, left_over = _cartons(order, lines, packed, data['cartons'])
            made = [_box(number + n, rows, data, confirm) for n, rows in enumerate(contents)]
    from .fulfillment_ship import invoice_boxes
    result = invoice_boxes(order, invoice, boxes + made, actor=actor)
    return {'order_id': order.pk, 'boxes': [b['id'] for b in made], 'left_over': left_over, **result,
            'process_note': f"order~pack: {_said(made)}, on invoice {result['invoice_ida']}"}


def _said(boxes: List[dict]) -> str:
    said = [f"{b.get('type') or 'box'} {b['id']}: "
            + (', '.join(f"{i['quantity']:g} {i['description']}" for i in b['items']) or 'boxes')
            + (f" (weight {b['weight']:g} lb confirmed; goods {b['goods_weight']:g} lb)" if b.get('weight_confirmed') else '')
            for b in boxes]
    return '; '.join(said[:4]) + (f'; and {len(said) - 4} more' if len(said) > 4 else '')


def _cartons(order, lines, packed, asked) -> tuple:
    """(rows of each full carton, what is left over). WC2 PKQtyManual: 100 of an item packed 12
    to a carton makes 8 cartons, over every line of the item, and 4 are left for a box by hand."""
    asked = asked if isinstance(asked, dict) else {}
    mine = [l for l in lines.values() if l.item_fk_id and str(l.item_fk_id) == str(asked.get('item_id'))]
    if not mine:
        if str(asked.get('item_id')).isdigit():
            _refuse_hours(order, item_fk_id=int(asked['item_id']))
        _refuse('not_on_order', f'That item is not on order {order.ida or order.pk}. Nothing was packed.', status=400)
    each, quantity = carton_quantity(mine[0]), _number(asked.get('quantity'), 'quantity')
    if each <= 1:
        _refuse('no_carton_quantity', f'{_name(mine[0])} has no carton quantity. Enter how many go in a carton '
                f'(item prefs.shipping.pack.qty), or pack it as a box.')
    left = round(sum(left_to_pack(l, packed) for l in mine), 6)
    if quantity > left + EPSILON:
        _refuse('more_than_left', f'{_name(mine[0])}: {quantity:g} to pack and {left:g} left on order '
                f'{order.ida or order.pk}. Nothing was packed.')
    count = int((quantity + EPSILON) // each)
    if not count:
        _refuse('less_than_a_carton', f'{quantity:g} does not fill a carton of {each:g}. Pack it as a box.', status=400)
    if count > 500:
        _refuse('too_many_cartons', f'That makes {count} cartons. Pack at most 500 at a time.', status=400)
    contents = []
    for _ in range(count):
        need, rows = each, []
        for line in mine:
            take = min(need, left_to_pack(line, packed))
            if take > EPSILON:
                rows.append((line, round(take, 6)))
                packed[line.pk] = packed.get(line.pk, 0) + take
                need = round(need - take, 6)
            if need <= EPSILON:
                break
        contents.append(rows)
    return contents, round(quantity - count * each, 6)


def _pallet(order, boxes: List[dict], number: int, data: dict, confirm: bool) -> dict:
    ids = {str(i) for i in data['pallet']} if isinstance(data['pallet'], list) else set()
    loose = {b['id']: b for b in boxes if b.get('type') != 'pallet' and not b.get('parent_id')}
    if not ids or ids - set(loose):
        _refuse('not_a_loose_box', f'Not a loose box on order {order.ida or order.pk}: '
                f'{", ".join(sorted(ids - set(loose))) or "none named"}. A box goes on one pallet.', status=400)
    pallet = _box(number, [], {**data, 'type': 'pallet'}, confirm)
    goods = round(sum(float(loose[i].get('weight') or 0) for i in ids), 3)
    known = all(float(loose[i].get('weight') or 0) for i in ids)
    if pallet['weighed']:
        pallet['weight_confirmed'] = _check_weight(f'Pallet {number}', pallet['weight'], goods if known else None, confirm)
    pallet['weight'], pallet['goods_weight'] = pallet['weight'] or goods, goods
    for box_id in ids:
        loose[box_id]['parent_id'] = str(number)
    return pallet


def unpack(order, data: dict, actor) -> Dict[str, Any]:
    """{box: id, line_id?, quantity?}: the whole box undone, or a line, or some of it, taken out.
    A pallet undone frees its boxes. The box's invoice follows, and goes with its last box."""
    data = data or {}
    box_id = str(data.get('box') or '')
    held_by = next((doc for doc in (order, *shipments_of(order)) if any(b.get('id') == box_id for b in boxes_of(doc))), order)
    invoice = None if held_by is order else held_by
    boxes = copy.deepcopy(boxes_of(held_by))
    box = next((b for b in boxes if b.get('id') == box_id), None)
    if invoice is not None and closed_why(invoice):
        _refuse('box_invoiced', f'Box {box_id} is on invoice {invoice.ida or invoice.pk}, which {closed_why(invoice)}, so it '
                f'cannot be undone. Bring goods back with a credit memo, or have the payment or lock taken off first.')
    if box is None:
        _refuse('no_such_box', f'Order {order.ida or order.pk} has no box {box_id or "named"}.', status=404)
    out = f'{box.get("type") or "box"} {box_id}'
    if data.get('line_id'):
        row = next((i for i in box['items'] if str(i.get('line_id')) == str(data['line_id'])), None)
        if row is None:
            _refuse('not_in_box', f'That line is not in box {box_id}.', status=400)
        held = float(row['quantity'])
        take = _number(data['quantity'], 'quantity') if data.get('quantity') is not None else held
        if not take or take > held + EPSILON:
            _refuse('not_in_box', f'Box {box_id} holds {held:g} {row["description"]}; you asked to take out {take:g}.', status=400)
        share = take / held
        gone = round(float(row.get('weight') or 0) * share, 3)
        row['quantity'], row['weight'] = round(held - take, 6), round(float(row.get('weight') or 0) - gone, 3)
        box['items'] = [i for i in box['items'] if i['quantity'] > EPSILON]
        # The typed weight was of the box as it was: it is weighed again, or stands on its goods.
        box['goods_weight'] = round(max(0.0, float(box.get('goods_weight') or 0) - gone), 3)
        box.update(weight=box['goods_weight'], weighed=False, weight_confirmed=False)
        out = f'{take:g} {row["description"]} out of box {box_id}'
    if not data.get('line_id') or not box['items']:
        boxes.remove(box)
        for other in boxes:
            if other.get('parent_id') == box_id:
                other['parent_id'] = ''
    held_pallets = {b.get('parent_id') for b in boxes}
    boxes = [b for b in boxes if b.get('type') != 'pallet' or b.get('items') or b['id'] in held_pallets]    # an empty pallet goes
    if invoice is None:
        keep_boxes(order, boxes)
        return {'order_id': order.pk, 'unpacked': out, 'process_note': f'order~unpack: {out}'}
    from .fulfillment_ship import invoice_boxes
    was = invoice.ida or invoice.pk
    result = invoice_boxes(order, invoice, boxes, actor=actor)
    return {'order_id': order.pk, 'unpacked': out, **result,
            'process_note': f"order~unpack: {out}, off invoice {was}{'' if boxes else ', which had no other box and is deleted'}"}


def refuse_not_owed(order, boxes: List[dict], on_invoice: Dict[int, float]) -> None:
    """Refuse boxes the order cannot invoice: a line cut, invoiced another way or turned into hours
    since the box was closed. ``on_invoice``: {line id: quantity} their invoice holds already."""
    lines = _lines_by_id(order)
    for line_id, quantity in quantities_in(boxes).items():
        more = round(quantity - on_invoice.get(line_id, 0), 6)
        if more <= EPSILON:
            continue
        holding = ', '.join(b['id'] for b in boxes if any(int(i.get('line_id') or 0) == line_id for i in b.get('items') or []))
        line = lines.get(line_id)
        if line is None and order.lines.filter(pk=line_id).exists():
            _refuse('sold_by_the_hour', f'{_name(order.lines.get(pk=line_id))} is sold by the hour, so it is not packed. '
                    f'Undo box {holding}, then use To Invoice on the order for its approved hours. Nothing was changed.')
        left = left_to_pack(line, {}) if line is not None else 0.0
        if more > left + EPSILON:
            name = _name(line) if line is not None else f'A line no longer on the order ({line_id})'
            _refuse('more_than_left', f'{name}: {more:g} to invoice from box {holding} and {left:g} left on order '
                    f'{order.ida or order.pk}. Undo the box and pack what is left. Nothing was changed.')


def refuse_waiting(order) -> None:
    """To Invoice takes what is in no box. Goods in a box on no invoice are still in the order's
    remaining, so invoicing the rest would take them too."""
    waiting = [b['id'] for b in boxes_of(order)]
    if waiting:
        _refuse('boxes_waiting', f'Box {", ".join(waiting)} of order {order.ida or order.pk} is packed and on no invoice, so '
                f'its goods would be invoiced twice. Open Pack: put the box on its invoice, or undo it. Then use To Invoice '
                f'for what is in no box.')


def refuse_boxed_quantity(invoice, sent_lines) -> None:
    """An invoice holds what its boxes hold: a line of packed goods changes by its box."""
    held = {line.pk: line for line in invoice.lines.all()}
    packed = quantities_in(boxes_of(invoice))
    now, changed = {}, set()

    def source(refs):
        found = ((refs or {}).get('source') or {}).get('order_line_id') if isinstance(refs, dict) else None
        return int(found) if str(found or '').isdigit() else None
    for line in held.values():
        now[line.pk] = (source(line.refs), float((line.quantity or {}).get('active') or 0))
    for n, sent in enumerate(l for l in sent_lines if isinstance(l, dict)):
        pk = int(sent['id']) if str(sent.get('id') or '').isdigit() else None
        quantity = sent.get('quantity') if isinstance(sent.get('quantity'), dict) else {}
        if pk in held:
            line_id, was = now[pk]
            new = 0.0 if sent.get('_delete') else float(quantity.get('active', was) or 0)
            now[pk] = (line_id, new)
        else:
            line_id, was, new = source(sent.get('refs')), 0.0, float(quantity.get('active') or 0)
            now[f'new {n}'] = (line_id, new)
        if line_id in packed and abs(new - was) > EPSILON:
            changed.add(line_id)
    for line_id in changed:
        total = round(sum(q for source_id, q in now.values() if source_id == line_id), 6)
        if abs(total - packed[line_id]) > EPSILON:
            holding = ', '.join(b['id'] for b in boxes_of(invoice)
                                if any(int(i.get('line_id') or 0) == line_id for i in b.get('items') or []))
            _refuse('boxed_quantity', f'Box {holding} holds {packed[line_id]:g} of this line and the invoice would say {total:g}. '
                    f'Change the box on the packing screen; the invoice follows it. Nothing was saved.')


def set_tracking(invoice, data: dict) -> Dict[str, Any]:
    """What the shipper records on an invoice of boxes, any of it, none of it required:
    {box, tracking}: that box's tracking number; {carrier?, service?, dt_shipped?, freight_cost?}: the
    shipment's (dt_shipped in epoch ms UTC; freight_cost is what the carrier charges us). Empty clears.
    No carrier is called."""
    data = data or {}
    boxes, shipping, notes = copy.deepcopy(boxes_of(invoice)), dict(invoice.shipping or {}), []
    name = f'Invoice {invoice.ida or invoice.pk}'
    if 'box' in data or 'tracking' in data:
        box_id = str(data.get('box') or '')
        if not isinstance(data.get('tracking'), str):
            _refuse('tracking_required', 'Send the tracking number of the box, or an empty one to clear it.', status=400)
        box = next((b for b in boxes if b.get('id') == box_id), None)
        if box is None:
            _refuse('no_such_box', f'{name} has no box {box_id or "named"}.', status=404)
        was, box['tracking'] = box.get('tracking') or '', data['tracking'].strip()
        notes.append(f'box {box_id} tracking from {was or "none"} to {box["tracking"] or "none"}')
    for key in ('carrier', 'service'):
        if key in data:
            was, shipping[key] = shipping.get(key) or '', str(data[key] or '').strip()
            notes.append(f'{key} from {was or "none"} to {shipping[key] or "none"}')
    if 'dt_shipped' in data:
        shipping['dt_shipped'] = int(_number(data['dt_shipped'], 'dt_shipped')) or None
        shipping['status'] = 'shipped' if shipping['dt_shipped'] else ''
        notes.append('ship date ' + ('recorded' if shipping['dt_shipped'] else 'cleared'))
    if 'freight_cost' in data:
        shipping['costs'] = {**(shipping.get('costs') or {}), 'actual': _number(data['freight_cost'], 'freight_cost')}
        notes.append('freight cost recorded')                       # the figure is not for everyone who reads the note
    if not notes:
        _refuse('nothing_to_record', 'Send the tracking of a box, or the carrier, service, dt_shipped or freight_cost.', status=400)
    invoice.shipping = shipping
    keep_boxes(invoice, boxes)
    return {'invoice_id': invoice.pk, 'process_note': 'invoice~tracking: ' + '; '.join(notes)}


def return_boxes(invoice) -> List[str]:
    """A deleted invoice's boxes go back to its order, still packed and on no invoice (WC2 PKShredInvoice), in the
    delete's own transaction (signals.py): if they cannot, the invoice stays. Their
    tracking numbers were that shipment's: kept, the old number would stand over the next one."""
    boxes = copy.deepcopy(boxes_of(invoice))
    if not boxes or invoice.parent_model != 'order' or not invoice.parent_id:
        return []
    from apps.transactions.models import Order
    order = Order.objects.select_for_update().filter(pk=invoice.parent_id).first()
    if order is None:
        return []
    for box in boxes:
        box['tracking'] = ''
    keep_boxes(order, boxes_of(order) + boxes)
    return [b['id'] for b in boxes]


def packing(order, code: str = '') -> Dict[str, Any]:
    """What the packing screen shows: every line of goods with what is left to pack, the boxes on
    no invoice, and those on each invoice, with why they can no longer change (closed).
    With ``code``, a scanned or typed item number, bar code or maker's part number, ``found`` is
    the line to pack: the first of that item with some left. Writes nothing."""
    lines, boxes = _lines_by_id(order), boxes_of(order)
    packed = quantities_in(boxes)
    boxed = quantities_in([*boxes, *(b for i in shipments_of(order) for b in boxes_of(i))])
    rows = []
    for line in lines.values():
        quantity = line.quantity if isinstance(line.quantity, dict) else {}
        each = unit_weight(line)
        rows.append({'line_id': line.pk, 'line_number': line.line_number, 'item_id': line.item_fk_id,
                     'item_ida': _name(line), 'item_name': (line.item or {}).get('description') or '',
                     'ordered': float(quantity.get('active') or 0), 'remaining': float(quantity.get('remaining') or 0),
                     'packed': round(boxed.get(line.pk, 0), 6), 'left': left_to_pack(line, packed),
                     'weight_each': round(each, 4) if each else None, 'carton': carton_quantity(line)})
    shipments = [{'invoice_id': i.pk, 'invoice_ida': i.ida or '', 'closed': closed_why(i), 'packages': boxes_of(i), 'carrier': i.shipping.get('carrier') or '',
                  'service': i.shipping.get('service') or '', 'dt_shipped': i.shipping.get('dt_shipped') or None} for i in shipments_of(order)]
    out = {'order_id': order.pk, 'lines': rows, 'packages': boxes, 'shipments': shipments, 'found': None}
    if str(code or '').strip():
        out['found'] = _scanned(order, rows, str(code).strip())
    return out


def _scanned(order, rows: List[dict], code: str) -> int:
    from apps.products.services.xref_lookup import find_item_by_any_identifier
    item = find_item_by_any_identifier(code)
    if item is None:
        _refuse('unknown_code', f'{code} is not an item number, bar code or part number here.', status=404)
    mine = [r for r in rows if r['item_id'] == item['item_id']]
    if not mine:
        _refuse_hours(order, item_fk_id=item['item_id'])
        _refuse('not_on_order', f'{item["item_ida"]} is not on order {order.ida or order.pk}. Put it back.')
    left = next((r for r in mine if r['left'] > 0), None)
    if left is None:
        _refuse('fully_packed', f'{item["item_ida"]} is fully packed or shipped on order {order.ida or order.pk}. '
                f'Put it back.')
    return left['line_id']
