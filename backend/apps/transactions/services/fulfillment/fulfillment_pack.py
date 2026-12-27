"""Packing: To Invoice with a weigh-and-count check in front.

Bill, 2026-12-26: "As items are packed they behave exactly as with workflow order to invoice. The only
difference is that users generally weight the items as they put them into the box to count and check
they grab the correct item." So order~pack checks what is in the packages, then runs order~to_invoice
with the packed quantities. From there the invoice and the order are as after any To Invoice: each pack
makes its own invoice, which is edited, locked, paid, journalized and deleted as one.

What was packed is kept as Package records (models/package.py; packages.py is their life after the
bench). They rule nothing: the same goods are not invoiced twice because the invoice takes them off the
order line's ``remaining``, and packing and To Invoice both take no more than that. A package still open
is on no invoice: the bench has set its goods aside, and no other package may take them.

The bench is where a mistake is cheap, so it is refused there: more than the line has left, a
line of another order, hours (To Invoice bills them from approved time), a package whose weight does not
fit its goods. The packer enters what the package weighs and what its empty carton weighs, and the rest is
held to the goods' own weight closely enough to miss no unit. A person may confirm a weight as it is, and
the package keeps who did and when.
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from apps.core.services.door import Refused

#: Box weights are in pounds, as the carriers ask for them.
LB_PER_KG = 1 / 0.45359237
#: How far a typed weight, less its carton, may be from the goods' own, in percent, and never more than
#: half the lightest unit in the package. Company Profile shipping.pack_check.weight_percent changes it.
WEIGHT_PERCENT = 3.0
EPSILON = 1e-6
#: The kinds a package is, and what an entry of ``packages`` may say.
SENT = frozenset({'package_id', 'items', 'cartons', 'kind', 'weight', 'tare', 'length', 'width', 'height', 'tracking',
                  'declared_value', 'confirm_weight'})
SIDES = ('length', 'width', 'height')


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


def left_to_pack(line, packed: Dict[int, float]) -> float:
    """What the line has left to invoice, less ``packed``: what open packages hold of it.
    A return is not packed."""
    remaining = float((line.quantity or {}).get('remaining') or 0)
    return max(0.0, round(remaining - packed.get(line.pk, 0), 6))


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


def _weight_percent() -> float:
    from apps.core.models import Setting
    profile = Setting.objects.filter(purpose='wc:company_profile', is_active=True).first()
    check = (((profile.config or {}).get('shipping') or {}).get('pack_check') or {}) if profile else {}
    return float(check.get('weight_percent', WEIGHT_PERCENT))


def _check_weight(label: str, weight: float, tare: float, goods: float, lightest: float, confirmed: bool) -> bool:
    """True when a person confirmed a weight that does not fit; refuses one that nobody confirmed.

    Weigh to count: what is left without the carton is the goods, within the percent and within half of the
    lightest unit, so one unit too many or too few of anything is seen."""
    net = weight - tare
    if abs(net - goods) <= min(goods * _weight_percent() / 100, lightest / 2) + EPSILON:
        return False
    if confirmed:
        return True
    why = ('Is something missing?' if net < goods else
           'Is something extra in it?' if tare else "Enter what the empty carton weighs, or is something extra in it?")
    _refuse('weight_differs', f'{label} weighs {weight:g} lb'
            + (f' with a carton of {tare:g} lb, so its goods weigh {round(net, 3):g} lb' if tare else '')
            + f'. By their unit weights they come to {round(goods, 3):g} lb. {why} '
            'Check the package, or confirm the weight as it is.')


# ── packing ───────────────────────────────────────────────────────────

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


def _rows(order, lines, packed: Dict[int, float], sent_items) -> List[tuple]:
    """The package's rows, each line once; ``packed`` is raised as they are taken."""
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
        _refuse('empty_box', 'There is nothing in the package. Add a line and a quantity.', status=400)
    return rows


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


def _measured(label: str, rows: List[tuple], sent: dict, held, actor) -> tuple:
    """(contents, measure) of a package of these (line, quantity) rows, with its weight checked. When a unit
    weight is not known the weight is kept as typed and checks nothing; goods_weight 0 says so. ``held`` is
    the open package this changes, or None."""
    items, goods, lightest, known = [], 0.0, 0.0, True
    for line, quantity in rows:
        each = unit_weight(line)
        known = known and bool(each)
        goods += (each or 0) * quantity
        lightest = min(lightest or each or 0, each or 0)
        item = line.item if isinstance(line.item, dict) else {}
        items.append({'line_id': line.pk, 'item_id': line.item_fk_id, 'ida': _name(line),
                      'description': str(item.get('description') or ''),
                      'quantity': quantity, 'weight': round((each or 0) * quantity, 3)})
    weight, tare = _number(sent.get('weight'), 'weight'), _number(sent.get('tare'), 'tare')
    if weight and tare >= weight:
        _refuse('carton_weighs_more', f'{label} weighs {weight:g} lb and its empty carton {tare:g} lb. '
                'Weigh the package with its goods in it.', status=400)
    goods_weight = round(goods, 3) if known else 0.0
    figures = {'goods_weight': goods_weight, 'tare': tare, 'weighed': bool(weight),
               'weight': weight or (round(goods + tare, 3) if known else 0.0)}
    confirmation = {'weight_confirmed': False, 'confirmed_by': '', 'dt_confirmed': 0}
    if weight and known:
        # A confirmation is of the package as it was: the same goods, at the same weights.
        was = held.measure if held is not None and _holds(held.contents) == _holds({'items': items}) else {}
        stands = was.get('weight_confirmed') is True and all(was.get(k) == v for k, v in figures.items())
        if stands:
            confirmation = {k: was.get(k, v) for k, v in confirmation.items()}
        elif _check_weight(label, weight, tare, goods, lightest, sent.get('confirm_weight') is True):
            confirmation = {'weight_confirmed': True, 'confirmed_by': _who(actor), 'dt_confirmed': int(time.time() * 1000)}
    return {'items': items}, {
        **figures, **confirmation, 'declared_value': _number(sent.get('declared_value'), 'declared_value'),
        **{side: _number(sent.get(side), side) for side in SIDES}}


def _holds(contents) -> dict:
    return {int(row['line_id']): float(row['quantity']) for row in (contents or {}).get('items') or []}


def _who(actor) -> str:
    user = getattr(actor, 'user', None)
    return (getattr(user, 'email', '') or f'contact {user.pk}') if user else getattr(actor, 'kind', '') or 'system'


def _as_sent(package) -> dict:
    """An open package as the bench would send it: what an entry that names it does not say stays as it is."""
    held = package.measure or {}
    return {'kind': package.kind, 'tracking': package.tracking, 'items': (package.contents or {}).get('items') or [],
            'weight': held.get('weight') if held.get('weighed') else 0, 'tare': held.get('tare'),
            'declared_value': held.get('declared_value'), **{side: held.get(side) for side in SIDES}}


def _checked(order, sent_packages, actor, *, lock: bool = False) -> tuple:
    """(the packages as they will be kept, unsaved; what is over full cartons), each weighed and counted
    against the order; refused at the first that is wrong. An entry with ``package_id`` is that open package,
    changed by what the entry says; the order's other open packages keep what they hold."""
    from apps.transactions.models.package import KINDS, OPEN, Package
    from .packages import _comment, next_number, quantities_in, tag
    if not isinstance(sent_packages, list) or not sent_packages or not all(isinstance(p, dict) for p in sent_packages):
        _refuse('nothing_to_pack', 'Say what to pack: "packages", each with its items, or cartons of an item.', status=400)
    rows_of = Package.objects.filter(order_id=order.pk, status=OPEN).order_by('pk')
    held = {p.pk: p for p in (rows_of.select_for_update() if lock else rows_of)}
    named = [p.get('package_id') for p in sent_packages if p.get('package_id')]
    for sent in sent_packages:
        unknown = sorted(set(sent) - SENT)
        if unknown:
            _refuse('not_a_package_field', f'A package is not packed with {", ".join(unknown)}. It takes: {", ".join(sorted(SENT))}.', status=400)
    for package_id in named:
        if not str(package_id).isdigit() or int(package_id) not in held or named.count(package_id) > 1:
            _refuse('not_an_open_package', f'Package {package_id} is not an open package of order {order.ida or order.pk}. '
                    'Nothing was packed.')
    named = {int(p) for p in named}
    lines, number, made, left_over = _lines_by_id(order), next_number(order), [], 0.0
    packed = quantities_in([p for p in held.values() if p.pk not in named])
    for sent in sent_packages:
        package = held[int(sent['package_id'])] if sent.get('package_id') else None
        if sent.get('cartons'):
            if package or sent.get('items'):
                _refuse('cartons_alone', 'Full cartons are new packages of one item. Send the items of a package apart.', status=400)
            contents, over = _cartons(order, lines, packed, sent['cartons'])
            left_over += over
        else:
            if package is not None:
                sent = {**_as_sent(package), **sent}
            contents = [_rows(order, lines, packed, sent.get('items'))]
        kind = str(sent.get('kind') or 'box')
        if kind not in KINDS:
            _refuse('not_a_kind', f'Goods are packed in a {", ".join(KINDS)}; you sent {kind!r}.', status=400)
        for rows in contents:
            one = package
            if one is None:
                one = Package(ida=tag(order, number), order_id=order.pk, status=OPEN, security_level=order.security_level)
                number += 1
            before = (one.measure or {}).get('dt_confirmed')
            one.contents, one.measure = _measured(f'{kind} {one.ida}', rows, sent, package, actor)
            if one.measure['weight_confirmed'] and one.measure['dt_confirmed'] != before:
                _comment(one, _confirmed(one), 'order~pack', getattr(actor, 'user', None))
            one.kind, one.customer_id = kind, order.customer_id or 0
            one.tracking = str(sent.get('tracking') or '').strip()
            one.check_groups()
            made.append(one)
    return made, left_over


def pack(order, data: dict, actor) -> Dict[str, Any]:
    """Check what is in the packages, then To Invoice it and close them.

    {packages: [package, ...], close?}  one invoice of these packages, each one of
        {items: [{line_id, quantity}], weight?, tare?, length?, width?, height?, tracking?, declared_value?,
         kind?, confirm_weight?}         weight is with its carton, tare the empty carton's
        {package_id, ...}                an open package, with anything of the above that changes
        {cartons: {item_id, quantity}, weight?, ...}  as many full cartons as the quantity makes, over
                                                      every line of that item; weight is of one carton
    ``close`` false keeps them open: checked and counted, on no invoice yet.
    """
    data = data or {}
    if data.get('close') not in (None, True, False):
        _refuse('close_is_yes_or_no', '"close" is true (invoice the packages) or false (keep them open).', status=400)
    made, left_over = _checked(order, data.get('packages'), actor, lock=True)
    from .packages import CLOSED, quantities_in, shipped_to
    answer = {'order_id': order.pk, 'left_over': left_over, 'invoice_id': 0, 'invoice_ida': '', 'messages': []}
    note = 'kept open'
    if data.get('close') is not False:
        from apps.core.services.verbs import run_command
        from apps.transactions.models import Invoice
        result = run_command(actor, 'to_invoice', 'order', order.pk, {
            'lines': [{'line_id': line_id, 'qty': quantity} for line_id, quantity in quantities_in(made).items()]})
        invoice, now = Invoice.objects.get(pk=result['invoice_id']), int(time.time() * 1000)
        for package in made:
            package.status, package.invoice_id, package.dt_packed = CLOSED, invoice.pk, now
            package.ship_to = shipped_to(invoice)
            package.carrier = package.carrier or invoice.ship_via or (invoice.shipping or {}).get('carrier') or ''
            package.service = package.service or (invoice.shipping or {}).get('service') or ''
        answer.update(invoice_id=invoice.pk, invoice_ida=invoice.ida or '', messages=result.get('messages') or [])
        note = f'on invoice {invoice.ida}'
    for package in made:
        package.save()
    return {**answer, 'packages': [p.pk for p in made], 'process_note': f'order~pack: {_said(made)}, {note}'}


def _confirmed(package) -> str:
    held = package.measure
    return (f"Weight confirmed as it is by {held['confirmed_by']}: {held['weight']:g} lb with a carton of {held['tare']:g} lb, "
            f"and goods of {held['goods_weight']:g} lb")


def _said(packages: list) -> str:
    """The confirmed weights first: the rest of a long note is cut short. Each package says its own in full."""
    packages = sorted(packages, key=lambda p: not p.measure['weight_confirmed'])
    said = [f'{p.kind} {p.ida}: ' + ', '.join(f"{i['quantity']:g} {i['ida']}" for i in p.contents['items'])
            + (f" (weight {p.measure['weight']:g} lb confirmed; goods {p.measure['goods_weight']:g} lb)"
               if p.measure['weight_confirmed'] else '') for p in packages]
    return '; '.join(said[:4]) + (f'; and {len(said) - 4} more' if len(said) > 4 else '')


def _shown(package) -> dict:
    """A package as the bench reads it. Its keys are the record's own columns, so the door shows each as a
    read of the package would."""
    return {'id': package.pk, **{name: getattr(package, name) for name in (
        'ida', 'kind', 'status', 'invoice_id', 'carrier', 'service', 'tracking', 'dt_packed', 'dt_shipped',
        'dt_delivered', 'contents', 'measure', 'insurance')}}


def packing(order, code: str = '', packages=None, actor=None) -> Dict[str, Any]:
    """What the packing screen shows: every line of goods with what is left to pack, the order's packages,
    and the invoices they are on. With ``code``, a scanned or typed item number, bar code or maker's part
    number, ``found`` is the line to pack: the first of that item with some left. With ``packages``, as
    order~pack takes them, ``checked`` is each as it would be kept, or the refusal. Writes nothing."""
    from apps.transactions.models import Invoice
    from .packages import OPEN, quantities_in, standing
    kept = list(standing(order_id=order.pk))
    boxed, aside = quantities_in([p for p in kept if p.status != OPEN]), quantities_in([p for p in kept if p.status == OPEN])
    rows = []
    for line in _lines_by_id(order).values():
        quantity = line.quantity if isinstance(line.quantity, dict) else {}
        each = unit_weight(line)
        rows.append({'line_id': line.pk, 'line_number': line.line_number, 'item_id': line.item_fk_id,
                     'item_ida': _name(line), 'item_name': (line.item or {}).get('description') or '',
                     'ordered': float(quantity.get('active') or 0), 'packed': round(boxed.get(line.pk, 0), 6),
                     'left': left_to_pack(line, aside),
                     'weight_each': round(each, 4) if each else None, 'carton': carton_quantity(line)})
    idas = dict(Invoice.objects.filter(pk__in={p.invoice_id for p in kept}).values_list('pk', 'ida'))
    out = {'order_id': order.pk, 'lines': rows, 'found': None, 'checked': [], 'packages': [_shown(p) for p in kept],
           'invoices': [{'id': pk, 'ida': ida or ''} for pk, ida in sorted(idas.items())]}
    if str(code or '').strip():
        out['found'] = _scanned(order, rows, str(code).strip())
    if packages is not None:
        out['checked'] = [{k: v for k, v in _shown(p).items() if k != 'id'} for p in _checked(order, packages, actor)[0]]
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
