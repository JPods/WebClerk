"""
Order Production Service — GAP-01

Manages the fulfillment workflow: Order → Work Orders, Material Draws,
Requisitions → Action Decision (partial/complete) → Invoice.

A partial shipment is order~to_invoice or order~pack: it invoices what is named through the
one conversion engine (partial_ship, a second engine with its own stock Pending, is gone).

All functions are single-purpose. Called from wcapi/manage.

Flow:
  1. spawn_workorder(order_id) → creates WO from order lines
  2. spawn_requisition(order_id, lines) → creates requisition for items to purchase
  3. record_production_action(order_id, action, lines) → partial ship or complete
  4. complete_order(order_id) → closes order, creates final invoice
"""
from __future__ import annotations
from typing import List, Dict, Optional
from django.db import transaction
from apps.transactions.models import Order, OrderLine, Invoice, InvoiceLine, WorkOrder, WorkOrderLine
from apps.transactions.models.base_line_model import left_to_convert, line_item_id
from apps.core.models import Pending
import time
from apps.core.services.access import new_record_level
from apps.core.services.door import Actor
from apps.core.services.save import save_record


def _now_ms():
    return int(time.time() * 1000)


def _is_made(order_line) -> bool:
    """An item a work order can make: it has a bill of materials or it is tracked (Bill, 2026-12-24,
    Q568). A charge, labor or freight is neither."""
    from apps.transactions.services.line_door import _is_tracked
    from apps.transactions.services.workorder_bom import _bom_children
    item_id = line_item_id(order_line)
    return bool(item_id) and (_is_tracked(int(item_id)) or bool(_bom_children(int(item_id))))


def _to_make(order) -> tuple:
    """([(order line, quantity)] a work order builds, [what is said of each line left off]). What an
    order line has left (left_to_convert, the same as an invoice), of an item that is made. A credit
    line returns goods and builds none."""
    make, left_off = [], []
    for line in OrderLine.objects.filter(order_id=order.pk).order_by('line_number', 'pk'):
        envelope = line.item if isinstance(line.item, dict) else {}
        name = envelope.get('ida_item') or envelope.get('description') or f'line {line.line_number}'
        quantity = left_to_convert(line.quantity)
        if not _is_made(line):
            left_off.append(f'{name} (not a made or stocked item)')
        elif quantity is None:
            left_off.append(f'{name} (nothing left on the order)')
        elif quantity['active'] < 0:
            left_off.append(f'{name} (a return)')
        else:
            make.append((line, quantity))
    return make, left_off


def spawn_workorder(order_id: int) -> Dict:
    """Create a Work Order from an Order's lines.

    Each order line with something left, of an item that is made, becomes a build line of what
    is left (_to_make); the answer names the lines left off. An order with nothing to make is
    refused. The line's status is its own list's: a document's is not written on it. The WO
    inherits customer, vendor, contact, and terms from the order.

    Returns: {workorder_id, line_count, status, messages}
    """
    from apps.core.services.door import Refused
    order = Order.objects.get(pk=order_id)
    make, left_off = _to_make(order)
    if not make:
        raise Refused(409, 'nothing_to_make', f'{order.ida or "This order"} has nothing for a work order to make: '
                      + ('; '.join(left_off) if left_off else 'it has no lines') + '.', {})

    now = _now_ms()

    with transaction.atomic():
        wo = WorkOrder.objects.create(
            status='planned',
            security_level=new_record_level('workorder'),
            parent_id=order.pk,
            parent_model='order',
            customer=order.customer,
            vendor=order.vendor,
            contact=order.contact,
            attention=order.attention,
            terms=order.terms,
            priority=order.priority,
            dt_created=now,
            dt_modified=now,
        )

        line_count = 0
        for ol, quantity in make:
            WorkOrderLine.objects.create(
                workorder=wo,
                line_type='build',          # an ordered item to make; complete builds it (workorder plan)
                line_number=ol.line_number,
                item_fk=ol.item_fk,
                # The item's envelope as the order line holds it: the line names its item on screen,
                # and the commitment check reads it (found 2026-11-30: without it on_wo was moved
                # for the item and the books read out of balance).
                item=dict(ol.item) if isinstance(ol.item, dict) else {},
                quantity=quantity,
                cost=ol.cost or {},
                metadata={'source': {'order_id': order.pk, 'order_line_id': ol.pk}},
                dt_created=now,
                dt_modified=now,
            )
            line_count += 1

        # Link WO back to order via flow
        flow = order.flow or {}
        children = flow.get('children', [])
        children.append({'type': 'workorder', 'id': wo.pk})
        flow['children'] = children
        order.flow = flow
        order.save(update_fields=['flow', 'dt_modified'])

    return {'workorder_id': wo.pk, 'line_count': line_count, 'status': 'planned',
            'messages': [f"Not on the work order: {'; '.join(left_off)}."] if left_off else []}


def record_production_action(actor, order_id: int, action_text: str, assigned_to: int = None) -> Dict:
    """A production note on an order: an Action, purpose 'production', made as the person acting.

    `new` action born under the order (_parent {link: 'order'}: refs.links.order and the order's
    customer, written by the door), then one save with its purpose, text, status (open,
    InProcess), the order's priority and whom it is assigned to (the lead, 2026-11-30; family 7 A). The order must be one
    the person can read.
    """
    from apps.core.services import select_lists
    from apps.core.services.door import Refused
    from apps.core.services.new import new_record
    text = (action_text or '').strip()
    if not text:
        raise Refused(400, 'action_text_required', 'Say what was done: "action_text".')
    if select_lists.unlisted('action', {'purpose': 'production'}):
        select_lists.add_value('action', 'purpose', 'production', label='Production note on an order')
    order = Order.objects.get(pk=order_id)
    with transaction.atomic():
        made = new_record(actor, 'action', {'_parent': {'link': 'order', 'id': order.pk}})
        from apps.core.models.action import Action
        action = Action.objects.get(pk=made.obj_id)
        values = {'purpose': 'production', 'action': {'en': text}, 'status': 'open',
                  'kanban_column': 'InProcess'}
        # The order's priority when it is one an Action may carry; an order with none ('0' on the
        # demo data) leaves the Action's own default (found in the browser, 2026-11-30: the note
        # was refused, value_not_listed).
        try:
            priority = int(order.priority)
        except (TypeError, ValueError):
            priority = 0
        if priority and not select_lists.unlisted('action', {'priority': priority}):
            values['priority'] = priority
        if assigned_to:
            values['assigned_to'] = [{'id': int(assigned_to)}]
        save_record(actor, values, model_key='action', record_id=action.pk, expected_version=action.version)
    return {'action_id': action.pk}


#: What completing does to an open line (Bill, 2026-11-30: "After order~complete it should be
#: 1 active, 0 remaining ... and quantity.cancel = 4"). The ordered quantity becomes what was
#: invoiced, the rest is kept as quantity.cancel, remaining is zero. The line's complete tick (c)
#: and a close do the same to a line: the rule is in normalize_quantity_map.
COMPLETING_DOES = ("Each open line is cut to what was invoiced: its ordered quantity (active) becomes the "
                   "invoiced quantity, the rest is kept on the line as canceled (quantity.cancel), and "
                   "remaining goes to zero. The order's total follows. Then the order's status becomes "
                   "complete, its open backorders are closed, and its open packages (packed, on no invoice) are "
                   "void. Documents made from this order are not changed.")
BACKORDER_CLOSED = ('complete', 'canceled')


def _currency() -> str:
    from apps.core.models import Setting
    profile = Setting.objects.filter(purpose='wc:company_profile', is_active=True).first()
    currency = ((profile.config or {}).get('currency') or {}) if profile else {}
    return currency.get('code') or currency.get('default_currency') or ''


def open_lines(order) -> Dict:
    """What "open" means (readme line-quantity.md): a line not is_complete whose remaining (active
    less what invoice lines took) is above zero. With each: its open backorders and the value
    canceled (remaining x the line's discounted unit)."""
    from apps.core.models.action import Action
    from apps.transactions.models import Purchase
    lines = []
    for line in order.lines.all().order_by('line_number', 'pk'):
        q = line.quantity if isinstance(line.quantity, dict) else {}
        remaining = float(q.get('remaining') or 0)
        if q.get('is_complete') or remaining <= 0:
            continue
        active = float(q.get('active') or 0)
        unit = float((line.totals or {}).get('discounted_unit') or (line.price or {}).get('unit') or 0)
        backorders = [{'id': a.pk, 'qty_remaining': float((a.metadata or {}).get('qty_backordered') or 0)
                       - float((a.metadata or {}).get('qty_fulfilled') or 0)}
                      for a in Action.objects.filter(project_ida='backorders', metadata__order_line_id=line.pk)
                      .exclude(status__in=BACKORDER_CLOSED)]
        item = line.item if isinstance(line.item, dict) else {}
        lines.append({'line_id': line.pk, 'line_number': line.line_number,
                      'item': item.get('ida_item') or item.get('ida') or item.get('name') or item.get('description') or '',
                      'active': active,
                      'invoiced': round(active - remaining, 6), 'remaining': remaining,
                      'value': round(remaining * unit, 2),
                      'backorders': backorders})
    made_from = [{'model': m._meta.model_name, 'id': d.pk, 'ida': d.ida, 'status': d.status}
                 for m in (WorkOrder, Purchase)
                 for d in m.objects.filter(parent_model='order', parent_id=order.pk)
                 .exclude(status__in=('complete', 'canceled')).order_by('pk')]
    from apps.transactions.services.fulfillment.packages import items_of, open_on
    packages = [{'id': p.pk, 'ida': p.ida, 'holds': ', '.join(f"{row['quantity']:g} {row['ida']}" for row in items_of(p))}
                for p in open_on(order.pk)]
    return {'open_lines': lines, 'open_line_count': len(lines), 'open_packages': packages,
            'value': round(sum(l['value'] for l in lines), 2), 'currency': _currency(),
            'made_from_left_open': made_from, 'completing_does': COMPLETING_DOES}


def complete_order(order_id: int, confirm_open_lines: Optional[int] = None, actor=None) -> Dict:
    """order~complete (Bill, 2026-11-29; quantities 2026-11-30): alerts first, then the edit.

    With open lines and no confirmation it is refused (409 open_lines) with the lines and what
    completing does; confirm_open_lines must equal the open lines now (409 count_changed). Then
    each open line goes through the save door, as the person acting, with
    quantity.active = what was invoiced, quantity.cancel += what was remaining, is_complete true
    (the normalizer then makes remaining zero): the same normalizer and the same Pending as a
    person's own edit of the quantity. Then the status becomes complete through the door.
    The order's open backorders are closed, and its open packages are void (packages.void_with_order, on the
    save of the status). No release of its own.
    """
    from apps.core.services.door import Refused
    order = Order.objects.get(pk=order_id)
    if order.status == 'complete':
        return {'order_id': order.pk, 'status': order.status, 'already_complete': True}
    found = open_lines(order)
    n = found['open_line_count']
    if n and confirm_open_lines is None:
        raise Refused(409, 'open_lines', f"{n} line(s) are still open. Completing cuts each to what was "
                      f"invoiced and cancels the rest ({found['value']:.2f} {found['currency']}).".replace(' )', ')'),
                      extra=found)
    if n and int(confirm_open_lines) != n:
        raise Refused(409, 'count_changed', f"You confirmed {confirm_open_lines} open line(s); there are {n} now. "
                      "Look at the lines again.", extra=found)
    acting = actor or Actor.system(source='order~complete')
    with transaction.atomic():
        if n:
            lines = []
            for row in found['open_lines']:
                line = OrderLine.objects.get(pk=row['line_id'])
                was = line.quantity or {}
                quantity = {**was, 'active': row['invoiced'], 'is_complete': True, 'remaining': 0,
                            'cancel': round(float(was.get('cancel') or 0) + row['remaining'], 6)}
                lines.append({'id': line.pk, '_dirty': True, 'quantity': quantity})
            order.refresh_from_db()
            save_record(acting, {'lines': lines}, model_key='order', record_id=order.pk,
                        expected_version=order.version)
        order.refresh_from_db()
        save_record(acting, {'status': 'complete'}, model_key='order', record_id=order.pk,
                    expected_version=order.version)
        from apps.transactions.services.fulfillment.fulfillment_backorder import close_backorders_for_order
        backorders_closed = close_backorders_for_order(
            order.pk, acting, f'order~complete {order.ida}: the order ended, so this backorder will not ship.')
    # The report (Bill, 2026-11-29: "It would be good to have a report for order~complete"): what
    # each line was before its remaining went to zero. Returned to the caller and kept in the Log.
    order.refresh_from_db()
    user = getattr(acting, 'user', None)
    report = {'order_id': order.pk, 'ida': order.ida, 'by': getattr(user, 'email', None) or acting.kind,
              'dt': int(time.time() * 1000),
              'lines': [{'line_id': l['line_id'], 'line_number': l['line_number'], 'item': l['item'],
                         'active_before': l['active'], 'active': l['invoiced'], 'invoiced': l['invoiced'],
                         'remaining_before': l['remaining'], 'remaining': 0, 'cancel': l['remaining'], 'value': l['value'],
                         'backorders_closed': [b['id'] for b in l['backorders']]}
                        for l in found['open_lines']],
              'value': found['value'], 'currency': found['currency'],
              'made_from_left_open': found['made_from_left_open'], 'backorders_closed': backorders_closed,
              'packages_voided': found['open_packages']}
    voided = ', '.join(p['ida'] for p in found['open_packages'])
    from apps.core.models.log import Log
    if n:       # with no open line the status save's own audit row is the whole story
        Log.write_or_queue('audit', 'order~complete', user=user, model_name='order', record_id=order.pk,
                           name=f"order~complete {order.ida}: {n} open line(s) cut to what was invoiced", details=report)
    return {'order_id': order.pk, 'status': 'complete', 'completed_lines': n, 'value': found['value'],
            'currency': found['currency'], 'made_from_left_open': found['made_from_left_open'],
            'report': report,
            'messages': [f'Open packages now void: {voided}. Take the goods out of them.'] if voided else [],
            'process_note': (f"order~complete: {n} open line(s) cut to what was invoiced, "
                             f"{found['value']:.2f} {found['currency']} canceled".rstrip()
                             + (f"; backorders closed: {', '.join('#%s' % b for b in backorders_closed)}" if backorders_closed else '')
                             if n else 'order~complete')
                            + (f'; open packages void: {voided}' if voided else '')}
