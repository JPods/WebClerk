"""What a partner says of the order made from our purchase, kept on the purchase.

The partner's callback and our own poll both bring it. Each wrote refs.links.bundle by a model save with
whatever the partner had sent (L7c-002, L7c-007). One writer now: the four values are checked, and the
purchase is saved through the door by the system, since the Connection was already proved and the purchase is
the one its own bundle was made from.
"""
from __future__ import annotations

from typing import Any, Dict

SOURCE = 'partner_status'


def _checked(answer: Any) -> Dict[str, Any]:
    """The four values as the entry holds them, or Refused naming the one that is wrong."""
    from apps.core.services.door import Refused

    def refuse(field: str, needs: str):
        raise Refused(400, 'bad_partner_status', f'{field} must be {needs}.', {'field': field})

    if not isinstance(answer, dict):
        refuse('the answer', 'an object')
    said: Dict[str, Any] = {}
    status = answer.get('status')
    if not isinstance(status, str) or not status.strip() or len(status) > 40:
        refuse('status', 'a status word of at most 40 characters')
    said['status'] = status.strip()
    for name, field in (('order_id', 'remote_order_id'), ('dt_approved', 'dt_approved')):
        value = answer.get(name)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value < 2 ** 63:
            refuse(name, 'a whole number')
        said[field] = value
    ida = answer.get('order_ida')
    if ida is not None:
        if not isinstance(ida, str) or len(ida) > 100:
            refuse('order_ida', 'text of at most 100 characters')
        said['remote_order_ida'] = ida
    return said


def record(purchase_id: int, bundle_uuid: str, answer: Any) -> None:
    """Put the partner's answer on the purchase's entry for this bundle. What it leaves out stands."""
    from django.db import transaction
    from apps.core.services.door import Actor, Refused
    from apps.core.services.save import save_record
    from apps.transactions.models import Purchase

    said = _checked(answer)
    with transaction.atomic():
        purchase = Purchase.objects.select_for_update().filter(pk=purchase_id).first()
        if purchase is None:
            raise Refused(404, 'not_found', f'Purchase {purchase_id} is not here.', {'purchase_id': purchase_id})
        entries = ((purchase.refs or {}).get('links') or {}).get('bundle') or []
        if not any(e.get('bundle_uuid') == bundle_uuid for e in entries):
            raise Refused(409, 'bundle_not_on_purchase', f'Purchase {purchase_id} does not list bundle {bundle_uuid}.',
                          {'purchase_id': purchase_id, 'bundle_uuid': bundle_uuid})
        kept = [{**e, **said} if e.get('bundle_uuid') == bundle_uuid else e for e in entries]
        if kept != entries:
            save_record(Actor.system(source=SOURCE), {'id': purchase.pk, 'refs.links.bundle': kept},
                        model_key='purchase')
