"""Packs and shipments recorded in metadata.shipping become boxes in shipping.packages (Q611).

The old order~pack kept a flat list, order.metadata.shipping.packed_lines, each entry marked with its
invoice once shipped; order~ship kept the carrier, tracking number and freight in
invoice.metadata.shipping. The packing slip and the packing screen read boxes. Entries of one shipment
with one tracking number and carrier become one box on the invoice they shipped on. Goods packed and on no
invoice (not shipped, or that invoice was since deleted) are still the order's to invoice, and a box is on
an invoice only: they are named in the order's comments.process, to be packed again or invoiced. The old
records are then removed, so a second run finds nothing.

A record that cannot be read is named, with why, and the migration stops with nothing changed.
One way: the boxes are the one record. Frozen: the shapes are literals here.
"""
from django.db import migrations, transaction
from django.utils import timezone

ORDER_KEYS = {'packed_lines', 'shipments'}
INVOICE_KEYS = {'carrier', 'tracking_number', 'ship_date', 'freight_cost', 'dt_shipped'}
COSTS = {'freight': 0.0, 'fuel_surcharge': 0.0, 'insurance': 0.0, 'handling': 0.0, 'estimated': 0.0,
         'actual': 0.0, 'customer': 0.0}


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
    """The record's metadata.shipping, or None; refused when it is not the shape the old commands wrote."""
    metadata = record.metadata if isinstance(record.metadata, dict) else {}
    if 'shipping' not in metadata:
        return None
    held = metadata['shipping']
    if not isinstance(held, dict) or set(held) - known:
        raise Unreadable(f'metadata.shipping is not what the old pack and ship wrote: {str(held)[:120]}')
    return held


def boxes_in(record):
    return list((record.shipping or {}).get('packages') or [])


def box(box_id, entries, lines, tracking):
    """One box of these entries. A line's weight was typed, in pounds."""
    items = []
    for e in entries:
        line = lines.get(int(e['line_id']))
        item = line.item if line is not None and isinstance(line.item, dict) else {}
        items.append({'line_id': int(e['line_id']), 'item_id': line.item_fk_id if line is not None else None,
                      'description': str(item.get('ida_item') or item.get('ida') or item.get('description') or ''),
                      'quantity': number(e.get('qty_packed'), 'qty_packed'), 'weight': number(e.get('weight'), 'weight')})
    weight = round(sum(i['weight'] for i in items), 3) if all(i['weight'] for i in items) else 0.0
    return {'id': str(box_id), 'parent_id': '', 'type': 'box', 'tracking': tracking, 'weight': weight,
            'goods_weight': 0.0, 'weighed': bool(weight), 'weight_confirmed': False,
            'dt_packed': int(max(number(e.get('dt_packed'), 'dt_packed') for e in entries)) or None,
            'length': 0.0, 'width': 0.0, 'height': 0.0, 'declared_value': 0.0, 'items': items, 'costs': dict(COSTS)}


def with_boxes(record, boxes):
    shipping = dict(record.shipping or {})
    packages = boxes_in(record) + boxes
    return {**shipping, 'packages': packages, 'package_count': sum(1 for b in packages if b.get('type') != 'pallet')}


def convert_order(order, held, Invoice, OrderLine):
    """(what was packed and is on no invoice, in words, {invoice id: (its boxes, the carrier typed at the pack)})."""
    entries = held.get('packed_lines') or []
    if not isinstance(entries, list):
        raise Unreadable('packed_lines is not a list')
    invoices = {i.pk: i for i in Invoice.objects.filter(parent_model='order', parent_id=order.pk)}
    groups = {}
    for e in entries:
        if not isinstance(e, dict) or not str(e.get('line_id')).isdigit():
            raise Unreadable(f'a packed line names no order line: {str(e)[:120]}')
        invoice_id = e.get('invoice_id') or None
        if invoice_id is not None and invoice_id not in invoices and Invoice.objects.filter(pk=invoice_id).exists():
            raise Unreadable(f'a packed line names invoice {invoice_id}, which is not of this order')
        key = (invoice_id, str(e.get('tracking_number') or '').strip(), str(e.get('carrier') or '').strip())
        groups.setdefault(key, []).append(e)
    lines = {l.pk: l for l in OrderLine.objects.filter(order_id=order.pk)}
    used = [int(b['id']) for r in invoices.values() for b in boxes_in(r) if str(b.get('id')).isdigit()]
    next_id, waiting, shipped = max(used or [0]) + 1, [], {}
    for (invoice_id, tracking, carrier), rows in groups.items():
        made = box(next_id, rows, lines, tracking)
        if invoice_id not in invoices:
            waiting += [f"{i['quantity']:g} {i['description'] or 'of line %s' % i['line_id']}" for i in made['items']]
        else:
            next_id += 1
            boxes, first = shipped.get(invoice_id, ([], ''))
            shipped[invoice_id] = (boxes + [made], first or carrier)
    return ', '.join(waiting), shipped


def noted(order, waiting):
    """The order's comments with a process note of these goods, in the shape comment_stamp writes."""
    comments = dict(order.comments) if isinstance(order.comments, dict) else {}
    process = comments.get('process') if isinstance(comments.get('process'), list) else []
    note = {'user': 'system', 'user_id': None, 'time': timezone.now().strftime('%b %d, %Y, %I:%M %p UTC'),
            'mgs': f'Packed before boxes were kept on the invoice, and on no invoice: {waiting}. '
                   'Pack them again, or use To Invoice.', 'source': 'migration transactions.0078'}
    return {**comments, 'process': [*process, note]}


def convert_invoice(invoice, held, boxes, carrier):
    tracking = str(held.get('tracking_number') or '').strip()
    for b in boxes:
        b['tracking'] = b['tracking'] or tracking
    shipping = with_boxes(invoice, boxes)
    paid, moment = number(held.get('freight_cost'), 'freight_cost'), int(number(held.get('dt_shipped'), 'dt_shipped'))
    weight = round(sum(b['weight'] for b in boxes), 3)
    notes = [str(shipping.get('notes') or '')]
    if held.get('ship_date'):
        notes.append(f"Ship date given: {held['ship_date']}")
    if tracking and not boxes:                          # no box to carry it
        notes.append(f'Tracking number: {tracking}')
    return {**shipping, 'status': shipping.get('status') or 'shipped',
            'carrier': shipping.get('carrier') or str(held.get('carrier') or '') or carrier,
            'dt_shipped': shipping.get('dt_shipped') or moment or None,
            'costs': {**COSTS, **(shipping.get('costs') or {}), **({'actual': paid} if paid else {})},
            'weight': {**(shipping.get('weight') or {'unit': 'lbs'}), **({'gross': weight} if weight else {})},
            'notes': '\n'.join(n for n in notes if n)}


def without_old(record):
    return {k: v for k, v in record.metadata.items() if k != 'shipping'} if isinstance(record.metadata, dict) else record.metadata


@transaction.atomic
def forward(apps, schema_editor):
    Order, Invoice, OrderLine = (apps.get_model('transactions', n) for n in ('Order', 'Invoice', 'OrderLine'))
    faults, writes, on_invoice = [], [], {}
    for order in Order.objects.filter(metadata__has_key='shipping').order_by('pk'):
        try:
            waiting, shipped = convert_order(order, old_shipping(order, ORDER_KEYS), Invoice, OrderLine)
        except Unreadable as e:
            faults.append(f'order {order.pk} ({order.ida}): {e}')
            continue
        on_invoice.update(shipped)
        writes.append((Order, order.pk, {'metadata': without_old(order), **({'comments': noted(order, waiting)} if waiting else {})}))
    ids = set(on_invoice) | set(Invoice.objects.filter(metadata__has_key='shipping').values_list('pk', flat=True))
    for invoice in Invoice.objects.filter(pk__in=ids).order_by('pk'):
        try:
            held = old_shipping(invoice, INVOICE_KEYS) or {}
            shipping = convert_invoice(invoice, held, *on_invoice.get(invoice.pk, ([], '')))
        except Unreadable as e:
            faults.append(f'invoice {invoice.pk} ({invoice.ida}): {e}')
            continue
        writes.append((Invoice, invoice.pk, {'shipping': shipping, 'metadata': without_old(invoice)}))
    if faults:
        raise RuntimeError('transactions.0078 changed nothing. Correct metadata.shipping of these and run it again: '
                           + '; '.join(faults))
    for model, pk, values in writes:
        model.objects.filter(pk=pk).update(**values)
    if writes:
        print(f'  transactions.0078: the old packing records of {len(writes)} orders and invoices are now boxes')


class Migration(migrations.Migration):
    dependencies = [('transactions', '0077_time_entry_status_applied')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
