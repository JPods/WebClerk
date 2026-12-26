"""Serial commands at the door (Bill, 2026-11-29): serial~issue and serial~return.

They run the Serial model's own lifecycle (Serial.issue_on_invoice, Serial.return_from_customer
through serial_lifecycle), as every command does: authorize, lock, hooks before and after, the
write, the audit Log. _manage assign_serial_on_ship and return_serial call these; there is no
second path (the products routes serials/<id>/issue/ and /return/ had no caller and are gone).
"""
from __future__ import annotations

from typing import Any, Dict


def issue(ctx) -> Dict[str, Any]:
    """Issue the unit to a customer on an invoice and start its warranty clock.

    {customer_id, invoice_id?, invoice_line_id?, warranty_months?, shelf_life_days?}; the customer and invoice
    become the serial's refs.links. A term the caller does not name comes from the unit's item
    (item.config.warranty: {days, shelf_life: {days}}), and failing that is 12 months and 90 days.
    """
    from apps.core.services.door import Refused
    from apps.products.services.serial.serial_lifecycle import assign_serial_on_ship
    data = ctx.data or {}
    if not data.get('customer_id'):
        raise Refused(400, 'customer_required', 'Name the customer the unit goes to: "customer_id".')
    terms = _item_terms(ctx.obj)
    months, days = data.get('warranty_months'), None
    if months is None:
        days, months = (terms.get('days') or None), 12
    shelf = data.get('shelf_life_days')
    if shelf is None and terms.get('days'):
        shelf = (terms.get('shelf_life') or {}).get('days')
    return assign_serial_on_ship(ctx.obj.pk, int(data['customer_id']), data.get('invoice_id'),
                                 data.get('invoice_line_id'), months, shelf, warranty_days=days)


def _item_terms(serial) -> Dict[str, Any]:
    """The warranty terms the unit's item carries, or {}."""
    from apps.products.models.item import Item
    config = Item.objects.filter(pk=serial.item_id).values_list('config', flat=True).first() if serial.item_id else None
    terms = (config or {}).get('warranty') if isinstance(config, dict) else None
    return terms if isinstance(terms, dict) else {}


def return_(ctx) -> Dict[str, Any]:
    """Take the unit back from its customer; it waits, returned, for inspection before it is sold again.

    {reason?, warehouse_id?}.
    """
    from apps.products.services.serial.serial_lifecycle import return_serial
    data = ctx.data or {}
    return return_serial(ctx.obj.pk, data.get('reason', ''), data.get('warehouse_id'))


def register() -> None:
    from apps.core.services.verbs import register_command
    register_command('serial', 'issue', issue, says=('serial_id', 'serial_number'))
    register_command('serial', 'return', return_, says=('serial_id', 'waiting_for'))
    from apps.products.services.serial.serial_receive import stock
    register_command('serial', 'stock', stock, says=('serial_id',))
