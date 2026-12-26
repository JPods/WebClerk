"""Receiving a serialized unit: one path (2026-11-30, the lead's ruling on family 7).

    receive_unit(actor, item_id, serial_ida, purchase_id=…, vendor_id=…, …)

`new` serial with its number, born under its item (a value link) and its purchase or vendor
(refs.links, written by the door: the purchase brings its vendor), then serial~stock: status
received, cost, warranty days, warehouse, the receipt's line in refs.source, the history entry.
One transaction. The _manage action create_serial_on_receive, the REST receive view and the bulk
receive all call this. Refused, with nothing made: a parent the caller cannot read, and a serial
number that already exists for the item.

serial~stock {cost?, warranty_days?, warehouse_id?, purchase_line_id?, receipt_line_id?, notes?} on a serial that has
not been received (no status yet). Named stock, not receive: cash~receive is a payment arriving, a
public command with no record, and one word keeps one meaning.
"""
from __future__ import annotations

from typing import Any, Dict, Optional


def stock(ctx) -> Dict[str, Any]:
    """The new unit enters stock: cost, warranty days, warehouse, the receipt's line (serial~stock)."""
    from apps.core.services.door import Refused
    serial = ctx.obj
    if serial.status not in (None, '', 'new'):
        raise Refused(409, 'already_received', f'Serial {serial.serial_ida} is {serial.status}; it is received once.')
    data = ctx.data or {}
    if data.get('purchase_line_id'):
        refs = dict(serial.refs or {})
        refs['source'] = {**(refs.get('source') or {}), 'purchase_line_id': int(data['purchase_line_id'])}
        type(serial).objects.filter(pk=serial.pk).update(refs=refs)
        serial.refs = refs
    if data.get('receipt_line_id'):
        refs = dict(serial.refs or {})
        refs['source'] = {**(refs.get('source') or {}), 'receipt_line_id': int(data['receipt_line_id'])}
        type(serial).objects.filter(pk=serial.pk).update(refs=refs)
        serial.refs = refs
    cost_before = (serial.config or {}).get('cost')
    serial.receive(cost=float(data.get('cost') or 0), warranty_days=int(data.get('warranty_days') or 0),
                   warehouse_id=data.get('warehouse_id'), notes=data.get('notes') or '')
    # An agent's cost is logged on the serial, here as at the save door (Q656, Q666).
    from apps.core.services import cost_log
    cost_log.logged(ctx.actor, 'serial', serial, [('config.cost', cost_before, (serial.config or {}).get('cost'))])
    return {'serial_id': serial.pk, 'serial_ida': serial.serial_ida, 'status': serial.status}


def receive_unit(actor, item_id: int, serial_ida: str, *, purchase_id: Optional[int] = None,
                 vendor_id: Optional[int] = None, purchase_line_id: Optional[int] = None, cost: float = 0.0,
                 warranty_days: int = 0, warehouse_id: Optional[int] = None, model_ida: str = '',
                 description: str = '', qr_code: str = '', notes: str = '',
                 receipt_line_id: Optional[int] = None) -> Dict[str, Any]:
    from django.db import transaction
    from apps.core.services.door import Refused
    from apps.core.services.new import new_record
    from apps.core.services.save import save_record
    from apps.core.services.verbs import run_command
    from apps.products.models import Serial
    serial_ida = (serial_ida or '').strip()
    if not serial_ida:
        raise Refused(400, 'serial_required', 'Name the unit: "serial_ida", its serial number.')
    if Serial.objects.filter(item_id=item_id, serial_ida=serial_ida).exists():
        raise Refused(409, 'serial_exists', f'Serial {serial_ida} already exists for item {item_id}.',
                      {'item_id': item_id, 'serial_ida': serial_ida})
    parents = [{'field': 'item_id', 'id': int(item_id)}]
    if purchase_id:
        parents.append({'link': 'purchase', 'id': int(purchase_id)})
    elif vendor_id:
        parents.append({'link': 'vendor', 'id': int(vendor_id)})
    with transaction.atomic():
        made = new_record(actor, 'serial', {'serial_ida': serial_ida, '_parent': parents})
        serial = Serial.objects.get(pk=made.obj_id)
        extra = {k: v for k, v in (('model_ida', model_ida), ('description', description), ('qr_code', qr_code)) if v}
        if extra:
            save_record(actor, extra, model_key='serial', record_id=serial.pk, expected_version=serial.version)
        return run_command(actor, 'stock', 'serial', serial.pk,
                           {'cost': cost, 'warranty_days': warranty_days, 'warehouse_id': warehouse_id,
                            'purchase_line_id': purchase_line_id, 'receipt_line_id': receipt_line_id,
                            'notes': notes})
