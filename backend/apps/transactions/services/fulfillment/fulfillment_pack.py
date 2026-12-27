"""Packing: To Invoice with a weigh-and-count check in front.

Bill, 2026-12-26: "As items are packed they behave exactly as with workflow order to invoice. The only
difference is that users generally weight the items as they put them into the box to count and check
they grab the correct item." So order~pack checks what is in the boxes, then runs order~to_invoice with
the packed quantities. From there the invoice and the order are as after any To Invoice: each pack makes
its own invoice, which is edited, locked, paid, journalized and deleted as one.

The boxes are the record of what was packed (what, how many, weight, which box), for the packing
documents. A box is an entry of the invoice's ``shipping.packages`` (common/schemas ShippingPackage;
WC2's LoadTag, its items WC2's LoadItem). It rules nothing: lower a line of the invoice and its boxes
follow (``follow_invoice``); delete the invoice and they go with it. The same goods are not invoiced
twice because the invoice takes them off the order line's ``remaining``, and packing and To Invoice both
take no more than that.

The bench is where a mistake is cheap, so it is refused there: more than the line has left, a
line of another order, hours (To Invoice bills them from approved time), a box whose weight does not
fit its goods. The weight is typed; a person may confirm it as it is, and the box keeps that it was
confirmed.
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
#: What goods are packed in.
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
    """The boxes an invoice was packed in."""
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


def left_to_pack(line, packed: Dict[int, float]) -> float:
    """What the line has left to invoice, less ``packed``: what the boxes being closed hold of it.
    A return is not packed."""
    remaining = float((line.quantity or {}).get('remaining') or 0)
    return max(0.0, round(remaining - packed.get(line.pk, 0), 6))


def keep_boxes(invoice, boxes: List[dict]) -> None:
    """Write the invoice's packing record: its boxes, their count, and what they weigh."""
    held = invoice.shipping or {}
    invoice.shipping = {**held, 'packages': boxes, 'package_count': len(boxes),
                        'weight': {**(held.get('weight') or {}), 'gross': round(sum(float(b.get('weight') or 0) for b in boxes), 3)}}
    invoice.save(update_fields=['shipping', 'dt_modified', 'version'])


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
    ids = [b.get('id') for invoice in shipments_of(order) for b in boxes_of(invoice)]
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
    if kind not in BOX_TYPES:
        _refuse('not_a_box_type', f'Goods are packed in a {", ".join(BOX_TYPES)}; you sent {kind!r}.', status=400)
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
        packed[line_id] = round(packed.get(line_id, 0) + quantity, 6)
        rows.append((line, quantity))
    if not rows:
        _refuse('empty_box', 'There is nothing in the box. Add a line and a quantity.', status=400)
    return rows


def pack(order, data: dict, actor) -> Dict[str, Any]:
    """Check what is in the boxes, then To Invoice it.

    {boxes: [box, ...]}  one invoice of these boxes, each one of
        {items: [{line_id, quantity}], weight?, length?, width?, height?, tracking?, declared_value?,
         type?, confirm_weight?}
        {cartons: {item_id, quantity}, weight?, ...}  as many full cartons as the quantity makes, over
                                                      every line of that item; weight is of one carton
    """
    made, packed, left_over = _checked(order, (data or {}).get('boxes'))
    from apps.core.services.verbs import run_command
    result = run_command(actor, 'to_invoice', 'order', order.pk, {
        'lines': [{'line_id': line_id, 'qty': quantity} for line_id, quantity in packed.items()]})
    from apps.transactions.models import Invoice
    invoice = Invoice.objects.get(pk=result['invoice_id'])
    keep_boxes(invoice, made)
    return {'order_id': order.pk, 'boxes': [b['id'] for b in made], 'left_over': left_over,
            'invoice_id': invoice.pk, 'invoice_ida': invoice.ida or '', 'messages': result.get('messages') or [],
            'process_note': f'order~pack: {_said(made)}, on invoice {invoice.ida}'}


def _said(boxes: List[dict]) -> str:
    said = [f"{b.get('type') or 'box'} {b['id']}: "
            + (', '.join(f"{i['quantity']:g} {i['description']}" for i in b['items']))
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
                packed[line.pk] = round(packed.get(line.pk, 0) + take, 6)
                need = round(need - take, 6)
            if need <= EPSILON:
                break
        contents.append(rows)
    return contents, round(quantity - count * each, 6)


def _checked(order, sent_boxes) -> tuple:
    """(the boxes as they will be recorded, {line id: quantity} in them, what is over full cartons),
    each box weighed and counted against the order; refused at the first that is wrong."""
    if not isinstance(sent_boxes, list) or not sent_boxes or not all(isinstance(b, dict) for b in sent_boxes):
        _refuse('nothing_to_pack', 'Say what to pack: "boxes", each with its items, or cartons of an item.', status=400)
    lines, packed, number, made, left_over = _lines_by_id(order), {}, _next_id(order), [], 0.0
    for sent in sent_boxes:
        if sent.get('cartons'):
            contents, over = _cartons(order, lines, packed, sent['cartons'])
            left_over += over
        else:
            contents = [_rows(order, lines, packed, sent.get('items'))]
        for rows in contents:
            made.append(_box(number, rows, sent, sent.get('confirm_weight') is True))
            number += 1
    return made, packed, left_over


def follow_invoice(invoice) -> List[str]:
    """After the invoice's lines are saved: a box holds no more of a line than the invoice has. What a
    line was lowered by, or a line taken off, comes out of the last box that holds it, and a box left
    empty goes. Returns what was done, in words. Nothing is refused."""
    boxes = copy.deepcopy(boxes_of(invoice))
    if not boxes:
        return []
    on_invoice: Dict[int, float] = {}
    for line in invoice.lines.all():
        source_id = ((line.refs or {}).get('source') or {}).get('order_line_id')
        if source_id:
            on_invoice[int(source_id)] = on_invoice.get(int(source_id), 0) + float((line.quantity or {}).get('active') or 0)
    said = []
    for line_id, held in quantities_in(boxes).items():
        extra = round(held - max(on_invoice.get(line_id, 0), 0), 6)
        for box in reversed(boxes):
            for row in box.get('items') or []:
                if extra <= EPSILON or int(row.get('line_id') or 0) != line_id:
                    continue
                quantity = float(row['quantity'])
                out = min(extra, quantity)
                gone = round(float(row.get('weight') or 0) * out / quantity, 3) if quantity else 0.0
                row['quantity'], row['weight'] = round(quantity - out, 6), round(float(row.get('weight') or 0) - gone, 3)
                # The typed weight was of the box as it was: it stands on its goods now.
                box['goods_weight'] = round(max(0.0, float(box.get('goods_weight') or 0) - gone), 3)
                box.update(weight=box['goods_weight'], weighed=False, weight_confirmed=False)
                extra = round(extra - out, 6)
                said.append(f'{out:g} {row.get("description") or "of a line"} out of box {box["id"]}')
            box['items'] = [i for i in box.get('items') or [] if float(i['quantity']) > EPSILON]
    if not said:
        return []
    keep_boxes(invoice, [b for b in boxes if b.get('items')])
    return [f'The packing record follows the invoice: {"; ".join(said)}.']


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


def packing(order, code: str = '', boxes=None) -> Dict[str, Any]:
    """What the packing screen shows: every line of goods with what is left to pack, and the boxes
    on each invoice. With ``code``, a scanned or typed item number, bar code or maker's part number,
    ``found`` is the line to pack: the first of that item with some left. With ``boxes``, as order~pack takes
    them, ``checked`` is each as it would be recorded, or the refusal: the bench closes a box and goes
    on to the next before invoicing them together. Writes nothing."""
    shipments = shipments_of(order)
    boxed = quantities_in([b for i in shipments for b in boxes_of(i)])
    rows = []
    for line in _lines_by_id(order).values():
        quantity = line.quantity if isinstance(line.quantity, dict) else {}
        each = unit_weight(line)
        rows.append({'line_id': line.pk, 'line_number': line.line_number, 'item_id': line.item_fk_id,
                     'item_ida': _name(line), 'item_name': (line.item or {}).get('description') or '',
                     'ordered': float(quantity.get('active') or 0), 'packed': round(boxed.get(line.pk, 0), 6),
                     'left': left_to_pack(line, {}),
                     'weight_each': round(each, 4) if each else None, 'carton': carton_quantity(line)})
    out = {'order_id': order.pk, 'lines': rows, 'found': None, 'checked': [], 'shipments': [{
        'invoice_id': i.pk, 'invoice_ida': i.ida or '', 'packages': boxes_of(i), 'carrier': i.shipping.get('carrier') or '',
        'service': i.shipping.get('service') or '', 'dt_shipped': i.shipping.get('dt_shipped') or None} for i in shipments]}
    if str(code or '').strip():
        out['found'] = _scanned(order, rows, str(code).strip())
    if boxes is not None:
        out['checked'] = _checked(order, boxes)[0]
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
