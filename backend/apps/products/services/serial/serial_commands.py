"""Serial commands at the door (Bill, 2026-11-29): serial~issue and serial~return.

They run the Serial model's own lifecycle (Serial.issue_on_invoice, Serial.return_from_customer
through serial_lifecycle), as every command does: authorize, lock, hooks before and after, the
write, the audit Log. The products routes serials/<id>/issue/ and /return/ and _manage
assign_serial_on_ship and return_serial call these; there is no second path.
"""
from __future__ import annotations

from typing import Any, Dict


def issue(ctx) -> Dict[str, Any]:
    """Issue the unit to a customer on an invoice and start its warranty clock.

    {customer_id, invoice_id?, invoice_line_id?, warranty_months? (12), shelf_life_days? (90)}; the customer and invoice
    become the serial's refs.links.
    """
    from apps.core.services.door import Refused
    from apps.products.services.serial.serial_lifecycle import assign_serial_on_ship
    data = ctx.data or {}
    if not data.get('customer_id'):
        raise Refused(400, 'customer_required', 'Name the customer the unit goes to: "customer_id".')
    return assign_serial_on_ship(ctx.obj.pk, int(data['customer_id']), data.get('invoice_id'),
                                 data.get('invoice_line_id'), data.get('warranty_months', 12),
                                 data.get('shelf_life_days'))


def return_(ctx) -> Dict[str, Any]:
    """Take the unit back from its customer; it waits, returned, for inspection before it is sold again.

    {reason?, warehouse_id?}.
    """
    from apps.products.services.serial.serial_lifecycle import return_serial
    data = ctx.data or {}
    return return_serial(ctx.obj.pk, data.get('reason', ''), data.get('warehouse_id'))


def register() -> None:
    from apps.core.services.verbs import register_command
    register_command('serial', 'issue', issue)
    register_command('serial', 'return', return_)
    from apps.products.services.serial.serial_receive import stock
    register_command('serial', 'stock', stock)
