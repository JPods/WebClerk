"""Allocation — a person's decision, recorded (Bill, 2026-09-19).

> "We usually made allocate a manual function with sales people looking at on_hand,
> available, and on_so to make decisions. On order did not allocate."

`allocated` is entered, never derived. No document moves it: not a quote, not an order,
not goods on order. A salesperson reads on_hand, available and on_so and decides which
goods are set aside for whom; `available = on_hand − allocated` follows from that.

Every allocation is a movement like any other, so it travels the same pending path and
carries who, when and why.
"""
from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any, Dict, Optional

from django.apps import apps as dj_apps
from django.core.exceptions import ValidationError
from django.db import OperationalError, transaction

from apps.core.models.pending import ALLOCATION_PURPOSE

logger = logging.getLogger(__name__)


def _move(item_id: int, delta: Decimal, *, acted_by: str, reason: str,
          order_id: Optional[int], verb: str) -> Dict[str, Any]:
    Item = dj_apps.get_model('products', 'Item')
    Pending = dj_apps.get_model('core', 'Pending')
    if not acted_by:
        raise ValidationError({'acted_by': 'an allocation records who made it'})
    with transaction.atomic():
        try:
            with transaction.atomic():          # held to the end, so the ceiling is of what is there now
                item = Item.objects.select_for_update(nowait=True).filter(pk=item_id).first()
        except OperationalError:
            item = Item.objects.filter(pk=item_id).first()      # another save holds it: this one waits its turn
        if item is None:
            raise ValidationError({'item_id': f'item {item_id} not found'})

        quantity = item.quantity or {}
        on_hand = Decimal(str(quantity.get('on_hand') or 0))
        # What is set aside is what the item holds and what still waits to apply to it.
        allocated = Decimal(str(quantity.get('allocated') or 0)) + sum(
            (Decimal(str((p.changes or {}).get('allocated') or 0)) for p in Pending.objects.filter(
                model_name='item', record_id=str(item_id), purpose=ALLOCATION_PURPOSE, dt_processed=0)), Decimal('0'))
        wanted = allocated + delta
        if wanted < 0:
            raise ValidationError({'qty': f'cannot release {abs(delta)} — only {allocated} is allocated'})
        if wanted > on_hand:
            raise ValidationError({'qty': f'cannot allocate {wanted} — only {on_hand} on hand'})

        pending = Pending.objects.create(
            model_name='item',
            record_id=str(item_id),
            purpose=ALLOCATION_PURPOSE,
            name=f"{verb} {abs(delta)} of item {item_id}",
            changes={'allocated': float(delta)},
            config={'item_id': item_id, 'source_type': 'allocation', 'source_id': order_id,
                    'by': acted_by, 'reason': reason, 'verb': verb},
        )
        pending.refresh_from_db()
        item.refresh_from_db()
    applied = pending.is_processed()
    quantity = item.quantity or {}
    logger.info("[allocate] %s %s of item %s by %s (%s), %s", verb, abs(delta), item_id, acted_by, reason,
                'applied' if applied else 'waiting')
    waiting = [] if applied else [
        f'Not applied yet: another save holds the item, so the {verb} of {float(abs(delta)):g} is waiting. It applies '
        'by itself when the item is free; the quantities shown do not include it.']
    return {'item_id': item_id, 'verb': verb, 'qty': float(abs(delta)), 'applied': applied, 'messages': waiting,
            'allocated': float(quantity.get('allocated') or 0),
            'available': float(quantity.get('available') or 0),
            'on_hand': float(quantity.get('on_hand') or 0)}


def allocate(item_id: int, qty, *, acted_by: str, reason: str = '',
             order_id: Optional[int] = None) -> Dict[str, Any]:
    """Set goods aside. Never more than is on hand."""
    if qty in (None, ''):
        raise ValidationError({'qty': 'say how much to set aside'})
    delta = Decimal(str(qty))
    if delta <= 0:
        raise ValidationError({'qty': 'allocate a positive quantity; use release to give it back'})
    return _move(item_id, delta, acted_by=acted_by, reason=reason, order_id=order_id, verb='allocate')


def release(item_id: int, qty, *, acted_by: str, reason: str = '',
            order_id: Optional[int] = None) -> Dict[str, Any]:
    """Give allocated goods back. Never more than is allocated."""
    if qty in (None, ''):
        raise ValidationError({'qty': 'say how much to give back'})
    delta = Decimal(str(qty))
    if delta <= 0:
        raise ValidationError({'qty': 'unallocate a positive quantity'})
    return _move(item_id, -delta, acted_by=acted_by, reason=reason, order_id=order_id, verb='release')


def allocation_history(item_id: int, limit: int = 50) -> list[dict]:
    """Who allocated what, and when — read from the pendings themselves."""
    Pending = dj_apps.get_model('core', 'Pending')
    rows = (Pending.objects.filter(model_name='item', record_id=str(item_id), purpose=ALLOCATION_PURPOSE)
            .order_by('-dt_created')[:limit])
    return [{'dt': r.dt_created, 'by': (r.config or {}).get('by'),
             'reason': (r.config or {}).get('reason'), 'verb': (r.config or {}).get('verb'),
             'qty': abs(float((r.changes or {}).get('allocated') or 0)),
             'order_id': (r.config or {}).get('source_id'),
             'applied': bool(r.dt_processed)} for r in rows]


__all__ = ['allocate', 'release', 'allocation_history']


# ── the commands: POST /wcapi/item/<id>/allocate/ and /unallocate/ ────
# ('release' is the edit hold's verb on every model, item included.)

def _command(verb):
    def base(ctx) -> Dict[str, Any]:
        """{qty, reason?, order_id?} — who is the actor; the item is the command's record."""
        from apps.core.services.door import Refused
        who = (getattr(ctx.user, 'email', None) or ctx.actor.describe()) if ctx.user else \
            ctx.actor.describe()
        try:
            return (allocate if verb == 'allocate' else release)(
                ctx.obj.pk, ctx.data.get('qty'), acted_by=who,
                reason=ctx.data.get('reason') or '', order_id=ctx.data.get('order_id'))
        except ValidationError as e:
            details = getattr(e, 'message_dict', None) or {'qty': e.messages}
            raise Refused(400, f'{verb}_refused', '; '.join(
                f'{k}: {" ".join(map(str, v))}' for k, v in details.items()), details)
    return base


def register() -> None:
    """Allocation is a person's manual isolation of stock: available = on_hand − allocated
    (Bill, 2026-09-19 and 2026-09-24)."""
    from apps.core.services.verbs import register_command
    moved = dict(says=('item_id', 'verb', 'applied', 'messages'), shows={'qty': 'quantity.allocated', 'allocated': 'quantity.allocated',
                                                  'available': 'quantity.available', 'on_hand': 'quantity.on_hand'})
    register_command('item', 'allocate', _command('allocate'), **moved)
    register_command('item', 'unallocate', _command('unallocate'), **moved)
