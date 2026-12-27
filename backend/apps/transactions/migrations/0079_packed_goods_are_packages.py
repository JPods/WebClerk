"""What was packed becomes Package records, and no document holds it any more (Bill, 2026-12-26).

Three old places held it: ``shipping.packages`` on a document (an array of boxes), an order's
``metadata.shipping.packed_lines`` (a flat list, each entry marked with its invoice once shipped), and an
invoice's ``metadata.shipping`` (its carrier, tracking number and freight). Boxes and entries on an invoice
become packages on that invoice; an entry on no invoice becomes an open package of its order, its goods set
aside for the bench to check and invoice. ``shipping.packages`` and ``shipping.package_count`` leave every
document, and the old metadata goes, so a second run finds nothing.

A record that cannot be read is named, with why, and the migration stops with nothing changed: a pallet, a
box on a document that is neither an order nor an invoice made from one, goods of no order line. One way.
Frozen: the shapes are literals here.
"""
import re
import uuid

from django.db import migrations, transaction
from django.utils import timezone

ORDER_KEYS = {'packed_lines', 'shipments'}
INVOICE_KEYS = {'carrier', 'tracking_number', 'ship_date', 'freight_cost', 'dt_shipped'}
DOCUMENTS = ('Quote', 'Order', 'Invoice', 'Purchase', 'WorkOrder', 'Receipt')
KINDS = ('box', 'envelope', 'tube')
LABEL = {'state': 'none', 'request_key': '', 'dt_requested': None, 'dt_bought': None, 'dt_voided': None,
         'carrier_shipment_id': '', 'document_id': 0, 'format': ''}
INSURANCE = {'insured': False, 'insured_value': 0.0, 'provider': '', 'policy': '',
             'claim': {'number': '', 'dt_filed': None, 'amount': 0.0, 'state': ''}}
COSTS = ('freight', 'fuel_surcharge', 'insurance', 'handling', 'actual')


class Unreadable(ValueError):
    pass


def number(value, what):
    try:
        out = float(value or 0)
    except (TypeError, ValueError):
        out = -1.0
    if not 0 <= out < float('inf'):
        raise Unreadable(f'{what} is {value!r}, not a number of zero or more')
    return out


def old_shipping(record, known):
    """The record's metadata.shipping, or {}; refused when it is not the shape the old commands wrote."""
    held = record.metadata.get('shipping') if isinstance(record.metadata, dict) else None
    if held in (None, {}):
        return {}
    if not isinstance(held, dict) or set(held) - known:
        raise Unreadable(f'metadata.shipping is not what the old pack and ship wrote: {str(held)[:120]}')
    return held


def boxes_in(record):
    held = (record.shipping if isinstance(record.shipping, dict) else {}).get('packages') or []
    if not isinstance(held, list) or not all(isinstance(b, dict) for b in held):
        raise Unreadable('shipping.packages is not a list of boxes')
    return held


def item_of(row, lines):
    """One order line's goods, as package.contents keeps them."""
    line_id = row.get('line_id')
    if not str(line_id).isdigit() or int(line_id) < 1:
        raise Unreadable(f'goods packed name no order line: {str(row)[:120]}')
    line = lines.get(int(line_id))
    if line is None and row.get('item_id') is None and not row.get('description'):
        raise Unreadable(f'goods packed are of order line {line_id}, which is not on the order')
    item = line.item if line is not None and isinstance(line.item, dict) else {}
    quantity = number(row.get('quantity'), 'quantity')
    if not quantity:
        raise Unreadable(f'goods packed of order line {line_id} have no quantity')
    return {'line_id': int(line_id), 'item_id': row.get('item_id') or (line.item_fk_id if line is not None else None),
            'ida': str(item.get('ida_item') or item.get('ida') or row.get('description') or ''),
            'description': str(item.get('description') or ''), 'quantity': quantity,
            'weight': number(row.get('weight'), 'weight'), 'lot': '', 'serials': [], 'is_dunnage': False, 'hazmat': ''}


def from_box(box, lines):
    """The package fields of one entry of shipping.packages."""
    kind = str(box.get('type') or 'box')
    if kind not in KINDS or box.get('parent_id'):
        raise Unreadable(f'box {box.get("id") or "?"} is {"on a pallet" if box.get("parent_id") else f"a {kind}"}, '
                         'and a package is a box, an envelope or a tube')
    items = [item_of(row, lines) for row in box.get('items') or []]
    if not items:
        raise Unreadable(f'box {box.get("id") or "?"} holds nothing')
    figures = {k: number(box.get(k), k) for k in ('weight', 'goods_weight', 'length', 'width', 'height', 'declared_value')}
    costs = box.get('costs') if isinstance(box.get('costs'), dict) else {}
    weighed = box.get('weighed') is True
    return {'kind': kind, 'tracking': str(box.get('tracking') or '').strip()[:120], 'contents': {'items': items},
            'dt_packed': int(number(box.get('dt_packed'), 'dt_packed')),
            'measure': {**figures, 'unit': 'lb', 'dim_unit': 'in', 'weighed': weighed,
                        'weight_confirmed': box.get('weight_confirmed') is True,
                        'tare': round(max(0.0, figures['weight'] - figures['goods_weight']), 3)
                        if weighed and figures['goods_weight'] else 0.0},
            'costs': {k: number(costs.get(k), k) for k in COSTS}}


def from_entries(entries, tracking):
    """The box of these packed_lines, as shipping.packages held one. A line's weight was typed, in pounds."""
    items = [{'line_id': e['line_id'], 'quantity': e.get('qty_packed'), 'weight': e.get('weight')} for e in entries]
    known = all(number(i['weight'], 'weight') for i in items)
    return {'type': 'box', 'tracking': tracking, 'items': items, 'weighed': known,
            'weight': round(sum(number(i['weight'], 'weight') for i in items), 3) if known else 0.0,
            'dt_packed': max(number(e.get('dt_packed'), 'dt_packed') for e in entries)}


def grouped(entries, order, invoices, Invoice):
    """{(invoice id or 0, tracking, carrier): entries} of an order's packed_lines. An entry whose invoice was
    since deleted is on none."""
    if not isinstance(entries, list):
        raise Unreadable('packed_lines is not a list')
    out = {}
    for e in entries:
        if not isinstance(e, dict) or not str(e.get('line_id')).isdigit():
            raise Unreadable(f'a packed line names no order line: {str(e)[:120]}')
        invoice_id = e.get('invoice_id') or 0
        if invoice_id and invoice_id not in invoices:
            if Invoice.objects.filter(pk=invoice_id).exists():
                raise Unreadable(f'a packed line names invoice {invoice_id}, which is not of this order')
            invoice_id = 0
        key = (invoice_id, str(e.get('tracking_number') or '').strip(), str(e.get('carrier') or '').strip())
        out.setdefault(key, []).append(e)
    return out


def ship_to(invoice):
    held = (invoice.shipping or {}).get('ship_to') or {}
    if not held.get('full_address'):
        held = (invoice.addresses or {}).get('ship_to') or {}
    return {key: str(held.get(key) or '') for key in ('company', 'attention', 'full_address', 'phone')}


def on_invoice(invoice, carrier, old):
    """The package fields its invoice gives it."""
    shipping = invoice.shipping if isinstance(invoice.shipping, dict) else {}
    shipped = int(number(shipping.get('dt_shipped') or old.get('dt_shipped'), 'dt_shipped'))
    delivered = int(number(shipping.get('dt_delivered'), 'dt_delivered')) if shipped else 0
    return {'invoice_id': invoice.pk, 'ship_to': ship_to(invoice), 'dt_shipped': shipped, 'dt_delivered': delivered,
            'status': 'delivered' if delivered else 'shipped' if shipped else 'closed',
            'carrier': (carrier or shipping.get('carrier') or str(old.get('carrier') or '') or invoice.ship_via or '')[:80],
            'service': str(shipping.get('service') or '')[:80]}


def of_order(order, Invoice, OrderLine, old_of):
    """The field values of every package this order's records hold."""
    lines = {line.pk: line for line in OrderLine.objects.filter(order_id=order.pk)}
    invoices = {i.pk: i for i in Invoice.objects.filter(parent_model='order', parent_id=order.pk).order_by('pk')}
    made = [{**from_box(b, lines), 'status': 'open', 'invoice_id': 0, 'dt_packed': 0} for b in boxes_in(order)]
    for invoice in invoices.values():
        old = old_of(invoice)
        made += [{**from_box(b, lines), **on_invoice(invoice, '', old)} for b in boxes_in(invoice)]
    entries = old_shipping(order, ORDER_KEYS).get('packed_lines') or []
    for (invoice_id, tracking, carrier), rows in grouped(entries, order, invoices, Invoice).items():
        invoice = invoices.get(invoice_id)
        old = old_of(invoice) if invoice else {}
        fields = from_box(from_entries(rows, tracking or str(old.get('tracking_number') or '').strip()), lines)
        made.append({**fields, **(on_invoice(invoice, carrier, old) if invoice else
                                  {'status': 'open', 'invoice_id': 0, 'dt_packed': 0, 'carrier': carrier[:80]})})
    return made


def without_packages(record):
    held = record.shipping
    return {k: v for k, v in held.items() if k not in ('packages', 'package_count')} if isinstance(held, dict) else held


def shipment(invoice, old, boxed):
    """An invoice's shipping once its old metadata is gone: the shipment's own facts, and what no package carries."""
    shipping = without_packages(invoice) or {}
    if not old:
        return shipping
    paid, moment = number(old.get('freight_cost'), 'freight_cost'), int(number(old.get('dt_shipped'), 'dt_shipped'))
    notes = [str(shipping.get('notes') or '')]
    if old.get('ship_date'):
        notes.append(f"Ship date given: {old['ship_date']}")
    if old.get('tracking_number') and not boxed:
        notes.append(f"Tracking number: {str(old['tracking_number']).strip()}")
    return {**shipping, 'status': shipping.get('status') or 'shipped',
            'carrier': shipping.get('carrier') or str(old.get('carrier') or ''),
            'dt_shipped': shipping.get('dt_shipped') or moment or None,
            'costs': {**(shipping.get('costs') or {}), **({'actual': paid} if paid else {})},
            'notes': '\n'.join(n for n in notes if n)}


def without_old(record):
    return {k: v for k, v in record.metadata.items() if k != 'shipping'} if isinstance(record.metadata, dict) else record.metadata


@transaction.atomic
def forward(apps, schema_editor):
    models = {name: apps.get_model('transactions', name) for name in (*DOCUMENTS, 'OrderLine', 'Package')}
    Order, Invoice, Package = models['Order'], models['Invoice'], models['Package']
    faults, writes, made, orders = [], [], [], {}

    def old_of(invoice):
        return old_shipping(invoice, INVOICE_KEYS)

    def fault(name, record, error):
        faults.append(f'{name.lower()} {record.pk} ({record.ida}): {error}')

    for name in DOCUMENTS:
        for record in models[name].objects.order_by('pk').iterator():
            try:
                boxes, held = boxes_in(record), 'shipping' in (record.metadata or {}) and name in ('Order', 'Invoice')
                if boxes and name == 'Invoice' and not (record.parent_model == 'order' and record.parent_id):
                    raise Unreadable('its packages are of no order')
                if boxes and name not in ('Order', 'Invoice'):
                    raise Unreadable('packages are of an order or its invoice')
                if name == 'Order' and (boxes or held):
                    orders[record.pk] = record
                elif name == 'Invoice' and boxes:
                    orders.setdefault(record.parent_id, None)
                if held:
                    old_shipping(record, ORDER_KEYS if name == 'Order' else INVOICE_KEYS)
                shipping = without_packages(record)
                if name == 'Invoice' and held:
                    boxed = bool(boxes) or (record.parent_model == 'order' and Order.objects.filter(
                        pk=record.parent_id, metadata__shipping__packed_lines__contains=[{'invoice_id': record.pk}]).exists())
                    shipping = shipment(record, old_of(record), boxed)
            except Unreadable as e:
                fault(name, record, e)
                continue
            values = {**({'shipping': shipping} if shipping != record.shipping else {}),
                      **({'metadata': without_old(record)} if held else {})}
            if values:
                writes.append((models[name], record.pk, values))
    for pk, order in sorted(orders.items()):
        order = order or Order.objects.filter(pk=pk).first()
        if order is None:
            faults.append(f'order {pk} is gone, and its invoices still name its packages')
            continue
        try:
            made += [(order, fields) for fields in of_order(order, Invoice, models['OrderLine'], old_of)]
        except Unreadable as e:
            fault('Order', order, e)
    if faults:
        raise RuntimeError('transactions.0079 changed nothing. Correct what these hold of their packages and run it '
                           'again: ' + '; '.join(faults))
    now, numbers = int(timezone.now().timestamp() * 1000), {}       # UTC epoch ms
    for order, fields in made:
        if order.pk not in numbers:
            given = [re.search(r'-b(\d+)$', ida or '') for ida in
                     Package.objects.filter(order_id=order.pk).values_list('ida', flat=True)]
            numbers[order.pk] = max([int(m.group(1)) for m in given if m] or [0])
        numbers[order.pk] += 1
        stem = order.ida if 0 < len(order.ida or '') <= 32 else str(order.pk)
        Package.objects.create(**{
            'uuid': uuid.uuid4(), 'ida': f'{stem}-b{numbers[order.pk]}', 'order_id': order.pk,
            'customer_id': order.customer_id or 0, 'security_level': order.security_level, 'dt_created': now, 'dt_modified': now,
            'label': LABEL, 'insurance': INSURANCE, 'events': [],
            'ship_to': {'company': '', 'attention': '', 'full_address': '', 'phone': ''}, **fields})
    for model, pk, values in writes:
        model.objects.filter(pk=pk).update(**values)
    if made:
        print(f'  transactions.0079: {len(made)} packages made from what orders and invoices held')


class Migration(migrations.Migration):
    dependencies = [('transactions', '0078_package')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
