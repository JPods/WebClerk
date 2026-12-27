"""Order commands at the door (Bill, 2026-11-29: "I am for doing it now so it is structured...
Users will need their hooks").

order~complete, order~pack, order~packing and order~pick run as every command does (verbs.run_command): the record must be
one the person sees and their role edits, within its edit scope; the row is locked; the code and
user hooks run before and after (order~complete_pre / _post, order~pack_pre / _post); the save
writes the audit Log, the change report. `_manage` complete_order is a thin caller.
"""
from __future__ import annotations

from typing import Any, Dict


def complete(ctx) -> Dict[str, Any]:
    """Complete the order; open lines are completed only when the caller confirms how many it saw.

    {confirm_open_lines?: N}. Without it an order with open lines is refused (409 open_lines) with
    the lines, the value and the documents made from the order;
    with it, each open line is saved as a person's complete tick saves it (production_fulfill).
    """
    from apps.transactions.services.production_fulfill import complete_order
    return complete_order(ctx.obj.pk, (ctx.data or {}).get('confirm_open_lines'), actor=ctx.actor)


def pack(ctx) -> Dict[str, Any]:
    """Packages checked by weight and count, then invoiced by order~to_invoice (fulfillment_pack.pack
    says what is sent)."""
    from apps.transactions.services.fulfillment.fulfillment_pack import pack as pack_packages
    return pack_packages(ctx.obj, ctx.data, ctx.actor)


def packing(ctx) -> Dict[str, Any]:
    """{code?, packages?}: the packing screen's lines and packages, the line a scanned code is, and a check of
    packages about to be packed; writes nothing (fulfillment_pack.packing)."""
    from apps.transactions.services.fulfillment.fulfillment_pack import packing as packing_of
    data = ctx.data or {}
    return packing_of(ctx.obj, data.get('code') or '', data.get('packages'), ctx.actor)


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
    from apps.core.services.access import OPERATIONS_ROLES
    from apps.core.services.verbs import NEW_DOCUMENT_POSTS, PARTY_POSTS, Holds
    # What was made from the lines left open (purchases, work orders) is the order's links (F7).
    # The purchases and work orders made from the lines left open: each goes to a caller who
    # could read it, in the answer and in the refusal that asks for confirmation (F7).
    made_from = Holds('purchase', of='model', by='id', says=('model',))
    # The open packages the order's end voids: each to a caller who could read it.
    open_packages = Holds('package', by='id', shows={'holds': 'contents.items.quantity'})
    # The refusal lists the open lines: the order's own lines, as the caller reads them on it.
    open_line = Holds('order', says=('line_id',), holds={'backorders': Holds('action', by='id', says=('qty_remaining',))},
                      shows={'line_number': 'lines.line_number', 'item': 'lines.item.ida_item',
                             'active': 'lines.quantity.active', 'invoiced': 'lines.quantity.active',
                             'remaining': 'lines.quantity.remaining', 'value': 'lines.totals.amount'})
    cut = {key: f'lines.quantity.{leaf}' for key, leaf in (
        ('active_before', 'active'), ('active', 'active'), ('invoiced', 'active'), ('remaining_before', 'remaining'),
        ('remaining', 'remaining'), ('cancel', 'cancel'))}
    report = Holds('order', says=('order_id', 'by', 'dt', 'currency', 'backorders_closed'),
                   shows={'value': 'totals.total'},
                   holds={'made_from_left_open': made_from, 'packages_voided': open_packages,
                          'lines': Holds('order', says=('line_id', 'backorders_closed'), shows={
                              **cut, 'line_number': 'lines.line_number', 'item': 'lines.item.ida_item',
                              'value': 'lines.totals.amount'})})
    register_command('order', 'complete', complete,
                     says=('order_id', 'completed_lines', 'currency', 'already_complete', 'messages'),
                     shows={'value': 'totals.total'},
                     holds={'made_from_left_open': made_from, 'report': report}, posts=('action', 'item', 'package'),
                     refused=Holds('order', says=('open_line_count', 'currency', 'completing_does'),
                                   shows={'value': 'totals.total'},
                                   holds={'open_lines': open_line, 'open_packages': open_packages,
                                          'made_from_left_open': made_from}))
    # Packing is order~to_invoice with a check in front, open to whoever that is open to. What it
    # writes is what To Invoice writes (convert.register).
    register_command('order', 'pack', pack, says=('order_id', 'packages', 'left_over', 'invoice_id', 'invoice_ida', 'messages'),
                     makes=('invoice',), posts=('package', 'invoice_line', 'action', 'time_entry', 'time_sheet', 'inventory_layer',
                                                'products.inventorymovement', *NEW_DOCUMENT_POSTS, *PARTY_POSTS))
    to_pack = Holds('order_line', by='line_id', says=('line_id',), shows={
        'item_id': 'item.item_id', 'item_ida': 'item.ida_item', 'item_name': 'item.description',
        'ordered': 'quantity.active', 'packed': 'quantity.staged',
        'left': 'quantity.remaining', 'weight_each': 'physical.weight', 'carton': 'item.item_id'})
    register_command('order', 'packing', packing, says=('order_id', 'found'),
                     holds={'lines': to_pack, 'packages': Holds('package', by='id'), 'checked': Holds('package'),
                            'invoices': Holds('invoice', by='id')}, roles=OPERATIONS_ROLES)
    # A pick line is the order line, with where the item's stock is: the bin and warehouse go to
    # a caller who reads the item's stock (F7).
    picked = Holds('order_line', by='line_id', says=('line_id',), shows={
        'item_id': 'item.item_id', 'item_ida': 'item.ida_item', 'item_name': 'item.description',
        'qty': 'quantity.remaining', 'bin_location': 'item:quantity.on_hand', 'warehouse': 'item:quantity.on_hand'})
    register_command('order', 'pick', pick, says=('order_id',), holds={'lines': picked}, roles=OPERATIONS_ROLES)
    register_command('order', 'packed', packed, says=('order_id',), shows={'lines': 'lines.quantity.staged'})
