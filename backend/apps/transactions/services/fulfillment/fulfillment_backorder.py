"""
Backorder Management Service — GAP-04

Tracks unfulfilled order line quantities. Backorder entries feed forecasting
and PO generation. Fulfillment clears backorder entries.

All functions single-purpose. Called from order_production.py and wcapi/manage.
"""
from __future__ import annotations
from typing import List, Dict
from django.db import transaction
from apps.core.models.action import Action
import time
from apps.core.services.door import Actor
from apps.core.services.save import save_record


def _now_ms():
    return int(time.time() * 1000)


def create_backorder_entries(lines: List[Dict]) -> List[int]:
    """Create Action records tracking backordered quantities.

    lines: [{'order_id', 'order_line_id', 'item_fk_id', 'qty_backordered'}, ...]

    Each backorder is an Action in the Backorders project (project_ida 'backorders') with
    metadata tracking the source order, line, item, and quantity.

    Returns: list of Action IDs created.
    """
    now = _now_ms()
    action_ids = []

    for line in lines:
        # Through the door, as every Action (core.models audit C-1, 2026-10-29).
        action = save_record(Actor.system(source='backorder'), dict(
            action={'en': f"Backorder: {line['qty_backordered']} units"},
            description={'en': f"Order #{line['order_id']} line #{line['order_line_id']}"},
            status='open',
            kanban_column='Backlog',
            priority=2,
            project_name='Backorders',
            project_ida='backorders',
            metadata={
                'health': 'backorder',
                'order_id': line['order_id'],
                'order_line_id': line['order_line_id'],
                'item_fk_id': line['item_fk_id'],
                'qty_backordered': line['qty_backordered'],
                'qty_fulfilled': 0,
            },
        ), model_key='action').obj
        action_ids.append(action.pk)

    return action_ids


def get_open_backorders(item_id: int = None) -> List[Dict]:
    """Get all open backorder entries, optionally filtered by item.

    Returns: list of {action_id, order_id, order_line_id, item_fk_id, qty_backordered, qty_fulfilled}
    """
    qs = Action.objects.filter(
        project_ida='backorders',
        status='open',
    )
    if item_id:
        qs = qs.filter(metadata__item_fk_id=item_id)

    results = []
    for a in qs:
        meta = a.metadata or {}
        results.append({
            'action_id': a.pk,
            'order_id': meta.get('order_id'),
            'order_line_id': meta.get('order_line_id'),
            'item_fk_id': meta.get('item_fk_id'),
            'qty_backordered': meta.get('qty_backordered', 0),
            'qty_fulfilled': meta.get('qty_fulfilled', 0),
            'qty_remaining': meta.get('qty_backordered', 0) - meta.get('qty_fulfilled', 0),
        })

    return results


def fulfill(ctx) -> Dict:
    """Count units fulfilled against a backorder; at zero left the Action is complete. {qty}.

    A count only (the lead, 2026-11-30): no stock moves and the order line is not touched. Refused:
    an Action that is not a backorder, a qty of 0 or less, a qty above what is left. The count
    (metadata.qty_fulfilled) is the command's to write; the status change at zero goes through the
    save door as the person acting.
    """
    from apps.core.services.door import Refused
    action = ctx.obj
    meta = dict(action.metadata or {})
    if action.project_ida != 'backorders' or not meta.get('order_line_id'):
        raise Refused(409, 'not_a_backorder', f'Action {action.pk} is not a backorder.')
    try:
        qty = float((ctx.data or {}).get('qty'))
    except (TypeError, ValueError):
        qty = 0
    if qty <= 0:
        raise Refused(400, 'qty_required', 'Say how many were fulfilled: "qty", above 0.')
    left = float(meta.get('qty_backordered') or 0) - float(meta.get('qty_fulfilled') or 0)
    if qty > left + 1e-9:
        raise Refused(409, 'over_fulfilled', f'{left:g} left on this backorder; {qty:g} is more than that.',
                      {'left': left, 'qty': qty})
    meta['qty_fulfilled'] = float(meta.get('qty_fulfilled') or 0) + qty
    Action.objects.filter(pk=action.pk).update(metadata=meta)
    remaining = round(left - qty, 6)
    if remaining <= 0:
        action.refresh_from_db()
        save_record(ctx.actor, {'status': 'complete', 'kanban_column': 'Complete'}, model_key='action',
                    record_id=action.pk, expected_version=action.version)
    action.refresh_from_db()
    return {'action_id': action.pk, 'qty_fulfilled': meta['qty_fulfilled'], 'qty_remaining': max(remaining, 0),
            'status': action.status}


def register() -> None:
    from apps.core.services.verbs import register_command
    register_command('action', 'fulfill', fulfill, says=('action_id', 'qty_fulfilled', 'qty_remaining'))


def get_backorder_summary_by_item() -> List[Dict]:
    """Aggregate open backorders by item for forecast/purchasing.

    Returns: [{item_fk_id, total_backordered, total_fulfilled, total_remaining}]
    """
    backorders = get_open_backorders()
    by_item: Dict[int, Dict] = {}

    for bo in backorders:
        item_id = bo['item_fk_id']
        if item_id not in by_item:
            by_item[item_id] = {'item_fk_id': item_id, 'total_backordered': 0, 'total_fulfilled': 0, 'total_remaining': 0}
        by_item[item_id]['total_backordered'] += bo['qty_backordered']
        by_item[item_id]['total_fulfilled'] += bo['qty_fulfilled']
        by_item[item_id]['total_remaining'] += bo['qty_remaining']

    return list(by_item.values())


def close_backorders_for_order(order_id: int, actor=None, reason: str = '') -> List[int]:
    """Close every open backorder Action of an order that has ended (Bill, 2026-11-30: "nothing
    should be left dangling"). order~complete and an order's cancel call this: the lines they
    point at will not ship. Through the door as the system, naming the person in the comment:
    closing them follows from the order ending, and a rep who may end the order sees no
    backorder of ours (Bill, 2026-12-26, Q705). Returns the Action ids."""
    from apps.core.services.comment_stamp import append_comment
    system = Actor.system(source='backorder')
    closed = []
    from django.db.models import Q
    from apps.transactions.models import OrderLine
    line_ids = list(OrderLine.objects.filter(order_id=order_id).values_list('pk', flat=True))
    for action in (Action.objects.filter(project_ida='backorders')
                   .filter(Q(metadata__order_id=order_id) | Q(metadata__order_line_id__in=line_ids))
                   .exclude(status__in=('complete', 'canceled')).order_by('pk')):
        append_comment(action, 'process', reason or 'The order ended; this backorder will not ship.',
                       user=getattr(actor, 'user', None), source='backorder')
        save_record(system, {'id': action.pk, 'version': action.version, 'status': 'canceled',
                             'comments': action.comments}, model_key='action')
        closed.append(action.pk)
    return closed
