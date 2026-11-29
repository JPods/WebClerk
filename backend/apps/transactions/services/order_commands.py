"""Order commands at the door (Bill, 2026-11-29: "I am for doing it now so it is structured...
Users will need their hooks").

order~complete and order~ship run as every command does (verbs.run_command): the record must be
one the person sees and their role edits, within its edit scope; the row is locked; the code and
user hooks run before and after (order.complete_pre / _post, order.ship_pre / _post); the save
writes the audit Log, the change report. `_manage` complete_order and ship_order are thin callers.
"""
from __future__ import annotations

from typing import Any, Dict


def complete(ctx) -> Dict[str, Any]:
    """order~complete: the order closes, its lines fulfilled or canceled (production_fulfill)."""
    from apps.transactions.services.production_fulfill import complete_order
    return complete_order(ctx.obj.pk)


def ship(ctx) -> Dict[str, Any]:
    """order~ship {shipping_data?, contact_id?}: invoice exactly what was packed, as the person
    acting (fulfillment_ship.ship_order)."""
    from apps.transactions.services.fulfillment.fulfillment_ship import ship_order
    data = ctx.data or {}
    return ship_order(ctx.obj.pk, data.get('shipping_data') or {}, data.get('contact_id'), actor=ctx.actor)


def register() -> None:
    from apps.core.services.verbs import register_command
    register_command('order', 'complete', complete)
    register_command('order', 'ship', ship)
