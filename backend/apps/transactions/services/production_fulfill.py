"""
Order Production Service — GAP-01

Manages the fulfillment workflow: Order → Work Orders, Material Draws,
Requisitions → Action Decision (partial/complete) → Invoice.

A partial shipment is fulfillment_ship.ship_order: it invoices what was packed through the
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
from apps.core.models import Pending
import time
from apps.core.services.door import Actor
from apps.core.services.save import save_record


def _now_ms():
    return int(time.time() * 1000)


def spawn_workorder(order_id: int) -> Dict:
    """Create a Work Order from an Order's lines.

    Each order line becomes a WO line. The WO inherits customer,
    vendor, contact, and terms from the order.

    Returns: {workorder_id, line_count, status}
    """
    order = Order.objects.get(pk=order_id)
    order_lines = OrderLine.objects.filter(order_id=order.pk)

    now = _now_ms()

    with transaction.atomic():
        wo = WorkOrder.objects.create(
            status='planned',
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
        for ol in order_lines:
            WorkOrderLine.objects.create(
                workorder=wo,
                line_type='build',          # an ordered item to make; complete builds it (workorder plan)
                line_number=ol.line_number,
                item_fk=ol.item_fk,
                quantity=ol.quantity or {},
                cost=ol.cost or {},
                status='planned',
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

    return {'workorder_id': wo.pk, 'line_count': line_count, 'status': 'planned'}


def record_production_action(order_id: int, action_text: str, assigned_to: int = None) -> Dict:
    """Create an Action record for production tracking.

    Used to track progress on order fulfillment — material draws,
    QC checks, packaging, etc.

    Returns: {action_id}
    """
    order = Order.objects.get(pk=order_id)

    action = save_record(Actor.system(source='production'), dict(
        action={'en': action_text},
        status='open',
        kanban_column='InProcess',
        priority=order.priority or 1,
        project_name=f'Order #{order.ida or order.pk}',
        project_ida=f'order-{order.pk}',
        contact_id=assigned_to,
        metadata={'source': {'model': 'order', 'id': order.pk}},
    ), model_key='action').obj

    return {'action_id': action.pk}


#: What completing does to an open line (Bill, 2026-11-29: "a 2 level confirm that the order will
#: be forced to drive open lines to zero").
COMPLETING_DOES = ("Each open line's remaining quantity is canceled (not invoiced) and released from "
                   "on_so; each open backorder for it is canceled; the order is completed and locked. "
                   "Documents made from this order are left open.")
BACKORDER_CLOSED = ('complete', 'canceled')


def _currency() -> str:
    from apps.core.models import Setting
    profile = Setting.objects.filter(purpose='wc:company_profile', is_active=True).first()
    currency = ((profile.config or {}).get('currency') or {}) if profile else {}
    return currency.get('code') or currency.get('default_currency') or ''


def open_lines(order) -> Dict:
    """What "open" means (readme line-quantity.md): a line not is_complete whose remaining (active
    less what invoice lines took) is above zero. With each: its open backorders, what is packed and
    not shipped, and the value canceled (remaining x the line's discounted unit)."""
    from apps.core.models.action import Action
    from apps.transactions.models import Purchase
    packed = {}
    for p in (((order.metadata or {}).get('shipping') or {}).get('packed_lines') or []):
        if isinstance(p, dict) and p.get('line_id') is not None:
            packed[int(p['line_id'])] = packed.get(int(p['line_id']), 0) + float(p.get('qty_packed') or 0)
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
                      'item': item.get('ida') or item.get('name') or '', 'active': active,
                      'invoiced': round(active - remaining, 6), 'remaining': remaining,
                      'value': round(remaining * unit, 2), 'packed': packed.get(line.pk, 0),
                      'backorders': backorders})
    made_from = [{'model': m._meta.model_name, 'id': d.pk, 'ida': d.ida, 'status': d.status}
                 for m in (WorkOrder, Purchase)
                 for d in m.objects.filter(parent_model='order', parent_id=order.pk)
                 .exclude(status__in=('complete', 'canceled')).order_by('pk')]
    return {'open_lines': lines, 'open_line_count': len(lines),
            'value': round(sum(l['value'] for l in lines), 2), 'currency': _currency(),
            'packed_not_shipped': [l for l in lines if l['packed']],
            'made_from_left_open': made_from, 'completing_does': COMPLETING_DOES}


def complete_order(order_id: int, confirm_open_lines: Optional[int] = None, actor=None) -> Dict:
    """order~complete. With no open line the order closes at once. With open lines it is refused
    (409 open_lines) with the lines and what completing would do, unless the caller confirms the
    count it saw: confirm_open_lines must equal the open lines now (409 count_changed otherwise).
    Confirmed, close_transaction (the one door a commitment leaves through) cancels every open
    line's remaining and releases it, the open backorders are canceled, and the order completes:
    one transaction, every change in the order's metadata.closed and the audit Log.
    """
    from apps.core.services.door import Refused
    from apps.transactions.services.close_transaction import close_transaction
    order = Order.objects.get(pk=order_id)
    if (order.metadata or {}).get('closed') or order.status == 'complete':
        return {'order_id': order.pk, 'status': order.status, 'already_closed': True}
    found = open_lines(order)
    n = found['open_line_count']
    if n and confirm_open_lines is None:
        raise Refused(409, 'open_lines', f"{n} line(s) are still open. Completing cancels their open quantity "
                      f"({found['value']:.2f} {found['currency']}).".replace(' )', ')'), extra=found)
    if n and int(confirm_open_lines) != n:
        raise Refused(409, 'count_changed', f"You confirmed {confirm_open_lines} open line(s); there are {n} now. "
                      "Look at the lines again.", extra=found)
    who = getattr(actor, 'user', None)
    acted_by = (getattr(who, 'email', '') or f'contact {getattr(who, "pk", "")}') if who else 'system'
    with transaction.atomic():
        reason = f'completed with {n} open line(s) canceled' if n else 'completed'
        closed = close_transaction('order', order.pk, reason=reason, acted_by=acted_by, status='complete')
        canceled_backorders = []
        for line in found['open_lines']:
            for bo in line['backorders']:
                save_record(Actor.system(source='order~complete'),
                            {'status': 'canceled', 'kanban_column': 'Complete'},
                            model_key='action', record_id=bo['id'],
                            expected_version=None)
                canceled_backorders.append(bo['id'])
        order.refresh_from_db()
        meta = dict(order.metadata or {})
        meta['closed'] = {**meta.get('closed', {}), 'lines': [
            {'line_id': l['line_id'], 'canceled': l['remaining'], 'value': l['value'], 'packed': l['packed'],
             'backorders_canceled': [b['id'] for b in l['backorders']]} for l in found['open_lines']],
            'value_canceled': found['value'], 'currency': found['currency'],
            'made_from_left_open': found['made_from_left_open']}
        Order.objects.filter(pk=order.pk).update(metadata=meta)
    return {'order_id': order.pk, 'status': 'complete', 'canceled_lines': n, 'value_canceled': found['value'],
            'currency': found['currency'], 'released': closed.get('released', {}),
            'backorders_canceled': canceled_backorders, 'made_from_left_open': found['made_from_left_open']}
