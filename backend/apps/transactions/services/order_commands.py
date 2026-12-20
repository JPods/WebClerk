"""Order commands at the door (Bill, 2026-11-29: "I am for doing it now so it is structured...
Users will need their hooks").

order~complete, order~ship, order~pack and order~pick run as every command does (verbs.run_command): the record must be
one the person sees and their role edits, within its edit scope; the row is locked; the code and
user hooks run before and after (order~complete_pre / _post, order~ship_pre / _post); the save
writes the audit Log, the change report. `_manage` complete_order and ship_order are thin callers.
"""
from __future__ import annotations

from typing import Any, Dict


def complete(ctx) -> Dict[str, Any]:
    """Complete the order; open lines are completed only when the caller confirms how many it saw.

    {confirm_open_lines?: N}. Without it an order with open lines is refused (409 open_lines) with
    the lines, what is packed and not shipped, the value and the documents made from the order;
    with it, each open line is saved as a person's complete tick saves it (production_fulfill).
    """
    from apps.transactions.services.production_fulfill import complete_order
    return complete_order(ctx.obj.pk, (ctx.data or {}).get('confirm_open_lines'), actor=ctx.actor)


def ship(ctx) -> Dict[str, Any]:
    """order~ship {shipping_data?, contact_id?}: invoice exactly what was packed, as the person
    acting (fulfillment_ship.ship_order)."""
    from apps.transactions.services.fulfillment.fulfillment_ship import ship_order
    data = ctx.data or {}
    return ship_order(ctx.obj.pk, data.get('shipping_data') or {}, data.get('contact_id'), actor=ctx.actor)


def pack(ctx) -> Dict[str, Any]:
    """Record what was packed, line by line, for order~ship to invoice.

    {packed_lines: [{line_id, qty_packed, tracking_number?, carrier?, weight?}]}
    (fulfillment_ship.confirm_pack: order.metadata.shipping.packed_lines).
    """
    from apps.transactions.services.fulfillment.fulfillment_ship import confirm_pack
    return confirm_pack(ctx.obj.pk, (ctx.data or {}).get('packed_lines') or [])


def pick(ctx) -> Dict[str, Any]:
    """The order's lines to pick, with their bins and quantities; writes nothing.

    (fulfillment_ship.generate_pick_list). A read, like totals and journal_preview, run as a
    command so the warehouse's hooks see it.
    """
    from apps.transactions.services.fulfillment.fulfillment_ship import generate_pick_list
    return {'order_id': ctx.obj.pk, 'lines': generate_pick_list(ctx.obj.pk)}


def packed(ctx) -> Dict[str, Any]:
    """What was packed in the order's shipment, by line, for its packing slip; writes nothing.

    (fulfillment_ship.packed_in_shipment; render_report prints the same figures.)
    """
    from apps.transactions.services.fulfillment.fulfillment_ship import packed_in_shipment
    return {'order_id': ctx.obj.pk, 'lines': {str(k): v for k, v in packed_in_shipment(ctx.obj).items()}}


def register() -> None:
    from apps.core.services.verbs import register_command
    register_command('order', 'complete', complete)
    register_command('order', 'ship', ship)
    register_command('order', 'pack', pack)
    register_command('order', 'pick', pick)
    register_command('order', 'packed', packed)
