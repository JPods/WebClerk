"""
Bundle → Order — Receiving side of PO→SO cross-instance commerce.

A received po_to_so bundle waits until a person imports it (Bill, 2026-12-18, Q354); import_order
then makes it a planned Order (Sales Order) with lines, through the door, as that person.

The bundle's cost→price mapping has already been applied by the sender.
The lines arrive with price populated. The receiving sales team reviews
and approves the Order.

On approval, the vendor sends back the SO id to the buyer via the
bundle approve endpoint.
"""
from __future__ import annotations

import copy
import logging
import time
from typing import Any, Dict

from django.db import transaction

from apps.sync.models.bundle import Bundle
from apps.core.services.door import Refused
from apps.transactions.models import Order
from apps.transactions.services.validate_status import may_move

logger = logging.getLogger(__name__)


#: Who makes an order of a received bundle, and who releases it (security audit M3, 2026-11-29).
ORDER_ROLES = ('superuser', 'admin', 'sales')
_HEADER = ("attention", "ship_via", "dt_needed")
#: Not written to the order, but kept on its bundle link for the person reviewing it: terms and
#: price level of a sale are this company's to set, from its own lists, and an order reads its
#: address, email and phone from the customer's records; they are not fields to type.
_FOR_REVIEW = ("terms", "price_level", "address_full", "email", "phone")
#: Tax, weight and size are left to the line: the door works them out for this company.
_LINE = ("line_number", "line_type", "price")
#: The sender's own record ids: here they would name another item, so they are left out.
_SENDERS_IDS = ("id", "item_id", "item_fk_id", "uuid", "uuid_item")


def import_order(actor, bundle: Bundle, payload: Dict[str, Any]) -> Dict[str, Any]:
    """A po_to_so bundle becomes a planned Order, saved through the door as the person importing
    it: what their role may not write is refused, as if they had typed it. Sales then reviews
    and approves it (approve_bundle_order)."""
    from apps.core.services.save import save_record
    lines_data = payload.get("lines")
    if not isinstance(lines_data, list) or not lines_data or not all(isinstance(x, dict) for x in lines_data):
        raise Refused(400, 'no_lines', 'The bundle carries no lines, so there is no order to make.', {})
    header = payload.get("header") if isinstance(payload.get("header"), dict) else {}
    sender = payload.get("sender") if isinstance(payload.get("sender"), dict) else {}
    bundle_uuid = payload.get("bundle_uuid", "")
    dt_now = int(time.time() * 1000)

    values = {f: header[f] for f in _HEADER if header.get(f) not in (None, '')}
    values["status"] = "planned"
    values["lines"] = [{
        **{f: copy.deepcopy(line[f]) for f in _LINE if line.get(f) not in (None, '', {})},
        # How far the buyer has received it is theirs; here the whole quantity is still to ship.
        "quantity": {"active": (line.get("quantity") or {}).get("active") or 0},
        "item": {k: v for k, v in (line.get("item") or {}).items() if k not in _SENDERS_IDS},
        "_dirty": True,
    } for line in lines_data]
    refs = {
        "tags": ["po_to_so"],
        "links": {"bundle": [{
            "bundle_uuid": bundle_uuid,
            "bundle_id": bundle.pk,
            "connection_id": bundle.connection_id,
            "connection_name": bundle.connection.name,
            "direction": "received",
            "type": "po_to_so",
            "dt_received": (bundle.response or {}).get("dt_received") or bundle.dt_created,
            "sender_purchase_id": sender.get("purchase_id"),
            "sender_purchase_ida": sender.get("purchase_ida", ""),
            **{f"sender_{f}": header[f] for f in _FOR_REVIEW if header.get(f)},
            "status": "pending-approval",
        }]},
    }
    flow = {"source": [{"type": "bundle", "id": bundle.pk, "bundle_uuid": bundle_uuid}], "children": []}
    made = save_record(actor, values, model_key='order', server_set={"refs": refs, "flow": flow}).obj
    return {"order_id": made.pk, "order_ida": made.ida or "", "lines_created": len(lines_data),
            "dt_unpacked": dt_now}


class WhichBundle(ValueError):
    """More than one received bundle carries the uuid, and the caller did not say which."""


def received_bundle(bundle_uuid: str, bundle_id=None):
    """The one received bundle an approval is for, or None when there is none.

    The sender chooses a bundle's uuid, so it names a bundle only together with the Connection it
    came over; two Connections may send the same one (bundle door review B7: approving one
    order released another). ``bundle_id`` says which; without it the uuid must name one bundle."""
    rows = Bundle.objects.filter(config__bundle_uuid=bundle_uuid, direction="pull")
    if bundle_id is not None:
        try:
            return rows.filter(pk=int(bundle_id)).first()
        except (TypeError, ValueError):
            return None
    found = list(rows.order_by("pk")[:2])
    if len(found) > 1:
        raise WhichBundle(f"More than one received bundle carries the uuid {bundle_uuid}. Approve the one you "
                          f"mean from the Connection Console, which names it by its id (bundle_id).")
    return found[0] if found else None


@transaction.atomic
def approve_bundle_order(bundle: Bundle, actor) -> Dict[str, Any]:
    """Approve the Order made from this received po_to_so bundle.

    Called by the vendor's sales team. The order is released the way a person releases one at the
    door: a save of its status through save_record as the approving ``actor``, so the release's
    checks, hooks, Pending and stock commitments happen once and by one path. An order that
    cannot be released raises the door's own Refused, and nothing of the approval is kept. A bundle
    is approved once, and an order that has moved on is not brought back (validate_status.may_move).
    Returns the SO id for callback to the buyer.

    Returns:
        {order_id, order_ida, bundle_uuid, status, connection_id}
    """
    if bundle is None:
        raise ValueError("No received bundle carries that uuid")
    bundle_uuid = (bundle.config or {}).get("bundle_uuid") or ""

    response = bundle.response or {}
    order_id = response.get("order_id")
    if not order_id:
        raise ValueError(f"Bundle {bundle_uuid} has no associated order")

    try:
        order = Order.objects.select_for_update().get(pk=order_id)
    except Order.DoesNotExist:
        raise ValueError(f"Order #{order_id} from bundle {bundle_uuid} not found")
    named = order.ida or f"#{order.pk}"

    # Read again under the order's lock: of two approvals at once, the second sees the first.
    bundle.refresh_from_db()
    response = bundle.response or {}
    if response.get("approved"):
        raise Refused(409, 'already_approved',
                      f"This bundle is approved already, and its order {named} is {order.status}. Nothing was "
                      f"changed and the buyer was not called again. To change the order's status, open the order.",
                      {"order_id": order.pk, "status": order.status, "dt_approved": response.get("dt_approved")})
    if not may_move('order', order.status, 'released'):
        raise Refused(409, 'status_not_releasable',
                      f"Order {named} is {order.status or 'without a status'}, and an order does not go from there "
                      f"to released, so the bundle was not approved. Open the order to see what was done with it.",
                      {"order_id": order.pk, "status": order.status})

    dt_now = int(time.time() * 1000)

    from apps.core.services.save import save_record

    # Update bundle link status in refs
    refs = copy.deepcopy(order.refs) if isinstance(order.refs, dict) else {}
    bundle_links = refs.get("links", {}).get("bundle", [])
    for bl in bundle_links:
        if bl.get("bundle_uuid") == bundle_uuid and bl.get("bundle_id", bundle.pk) == bundle.pk:
            bl["status"] = "approved"
            bl["dt_approved"] = dt_now
    refs.setdefault("links", {})["bundle"] = bundle_links
    # The link's approval is the server's to write; the status is the approver's, by their role.
    order = save_record(actor, {"id": order.pk, "status": "released"}, model_key="order",
                        server_set={"refs": refs}).obj

    # Update bundle response with approval
    response["approved"] = True
    response["dt_approved"] = dt_now
    bundle.response = response
    bundle.save(update_fields=["response", "dt_modified", "version"])

    logger.info(
        "PO→SO bundle approved: uuid=%s order=%s ida=%s",
        bundle_uuid, order.pk, getattr(order, "ida", ""),
    )

    return {
        "order_id": order.pk,
        "order_ida": getattr(order, "ida", ""),
        "bundle_uuid": bundle_uuid,
        "status": "approved",
        "connection_id": bundle.connection_id,
    }
