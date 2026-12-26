"""
Shipping / Packing Workflow Service
====================================

Pick list generation, shipment completion, and status tracking. Packing is fulfillment_pack.py.

Ship completion uses the conversion chain (order -> invoice) so that inventory
impacts, commission carry-forward, and parent/child linkage are handled by the
ONE PATH. The boxes shipped, their tracking and weights are on the invoice (shipping.packages).

Design rules:
  - All inventory changes go through Pending (try_apply on save).
  - Partial shipments create one invoice per shipment.
  - A box is on one document: the order until it ships, then its invoice (shipping.packages).
  - All datetimes are UTC (Axiom 14).
"""
from __future__ import annotations

import copy
import logging
import time
from typing import Any, Dict, List, Optional

from django.apps import apps as dj_apps
from django.db import transaction

from common.schemas.transaction_envelopes import TransactionShipping

logger = logging.getLogger(__name__)


def _now_ms() -> int:
    return int(time.time() * 1000)


def _get_order(order_id: int):
    """Fetch an Order by PK or raise ValueError."""
    Order = dj_apps.get_model("transactions", "Order")
    try:
        return Order.objects.get(pk=order_id)
    except Order.DoesNotExist:
        raise ValueError(f"Order #{order_id} not found")


def _get_order_lines(order):
    """Return all lines for an order."""
    OrderLine = dj_apps.get_model("transactions", "OrderLine")
    return list(OrderLine.objects.filter(order=order).order_by("line_number", "pk"))


def _extract_item_id(line) -> Optional[int]:
    """Extract item_id from a line's item_fk or item JSON."""
    fk_id = getattr(line, "item_fk_id", None)
    if fk_id:
        return int(fk_id)
    item_data = getattr(line, "item", None) or {}
    if isinstance(item_data, dict):
        return item_data.get("item_id") or item_data.get("id")
    return None


def _get_item_warehouse_info(item_id: Optional[int]) -> Dict[str, str]:
    """Look up bin location and warehouse name for an item.

    Checks item.metadata.warehouse first, then Warehouse records linked via refs.
    """
    if not item_id:
        return {"bin_location": "", "warehouse": ""}

    try:
        Item = dj_apps.get_model("products", "Item")
        item = Item.objects.get(pk=item_id)
    except Exception:
        return {"bin_location": "", "warehouse": ""}

    # Check item metadata for warehouse info
    meta = getattr(item, "metadata", None) or {}
    wh_info = meta.get("warehouse", {})
    if isinstance(wh_info, dict) and (wh_info.get("bin") or wh_info.get("location")):
        return {
            "bin_location": wh_info.get("bin", "") or wh_info.get("location", ""),
            "warehouse": wh_info.get("name", ""),
        }

    # Check refs for warehouse link
    refs = getattr(item, "refs", None) or {}
    links = refs.get("links", {})
    warehouse_ids = links.get("warehouse", [])
    if warehouse_ids:
        wh_id = warehouse_ids[0] if isinstance(warehouse_ids, list) else warehouse_ids
        try:
            Warehouse = dj_apps.get_model("products", "Warehouse")
            wh = Warehouse.objects.get(pk=wh_id)
            count = wh.count or {}
            return {
                "bin_location": count.get("bin", "") or count.get("shelf", ""),
                "warehouse": wh.name or "",
            }
        except Exception:
            pass

    return {"bin_location": "", "warehouse": ""}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def generate_pick_list(order_id: int) -> List[Dict[str, Any]]:
    """Generate a pick list for an order.

    Returns lines with item bin locations, quantities to pick.

    Returns:
        [{item_id, item_ida, item_name, qty, bin_location, warehouse}]
    """
    order = _get_order(order_id)
    lines = _get_order_lines(order)
    from .fulfillment_pack import boxes_of, left_to_pack, quantities_in
    packed = quantities_in(boxes_of(order))         # already in a box: not picked again
    pick_list = []

    for line in lines:
        to_pick = left_to_pack(line, packed)
        if not to_pick:
            continue

        item_id = _extract_item_id(line)
        item_data = getattr(line, "item", None) or {}
        item_ida = item_data.get("ida_item", "")
        item_name = item_data.get("description", "") or item_data.get("description_text", "")

        # Get warehouse/bin info
        wh_info = _get_item_warehouse_info(item_id)

        pick_list.append({
            "line_id": line.pk,
            "item_id": item_id,
            "item_ida": item_ida,
            "item_name": item_name,
            "qty": to_pick,
            "bin_location": wh_info["bin_location"],
            "warehouse": wh_info["warehouse"],
            "line_number": getattr(line, "line_number", 0),
        })

    # Sort by warehouse then bin for efficient picking
    pick_list.sort(key=lambda r: (r["warehouse"], r["bin_location"], r["line_number"]))

    return pick_list


def packed_in_shipment(order) -> Dict[int, float]:
    """{order line id: quantity} packed in the order's shipment, for its packing slip (Bill,
    2026-12-18, Q314): what is packed and not yet shipped, or once all has left, the last
    shipment. Empty when nothing was packed."""
    from .fulfillment_pack import boxes_of, quantities_in, shipments_of
    waiting = boxes_of(order)
    if waiting:
        return quantities_in(waiting)
    shipped = shipments_of(order)
    return quantities_in(boxes_of(shipped[-1])) if shipped else {}


@transaction.atomic
def ship_order(
    order_id: int,
    shipping_data: Dict[str, Any],
    contact_id: Optional[int] = None,
    *,
    actor,
    boxes: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Ship what was packed: invoice exactly those lines and quantities.

    Bill, 2026-09-23 (gap 4): a shipment invoices exactly the lines and quantities
    shipped, through the one conversion engine, carrying terms, price level and rep like
    any order→invoice. No line-less invoices.

    What is shipped is what is in the order's boxes (fulfillment_pack: order.shipping.packages),
    all of them or the ``boxes`` named. The one engine (``convert_record``) builds the invoice
    from the order as ``actor``; the packed quantity replaces each line's remaining, and the
    invoice is saved once with its lines and its boxes. The boxes then leave the order: a box is
    on one document.

    Args:
        order_id: PK of the source Order
        shipping_data: {carrier, service, tracking_number, freight_cost}; the tracking number is
            for each box that has none of its own, freight_cost is what the carrier charges us
        contact_id: optional contact override on the invoice
        actor: who is shipping (apps.core.services.door.Actor)
        boxes: ids of the boxes to ship; all of them when not given

    Returns:
        {invoice_id, invoice_ida, boxes, lines_shipped, lines_remaining, order_status}
    """
    from apps.transactions.services.convert.convert import convert_record

    from .fulfillment_pack import boxes_of, boxes_to_ship, keep_boxes, quantities_in

    going = copy.deepcopy(boxes_to_ship(_get_order(order_id), boxes))
    shipped_qty = quantities_in(going)
    shipped_lines: list = []

    def take(review_lines):
        lines = shipped_lines
        for review in review_lines:
            source_line_id = ((review.get("refs") or {}).get("source") or {}).get("order_line_id")
            qty = shipped_qty.pop(source_line_id, 0)
            if not qty:
                continue
            remaining = float((review.get("quantity") or {}).get("remaining", 0) or 0)
            if qty > remaining:
                raise ValueError(f"Order line {source_line_id}: {qty} packed, but only "
                                 f"{remaining} is left to invoice. Correct the pack before "
                                 f"shipping.")
            review["quantity"] = {**review["quantity"], "active": qty, "staged": qty,
                                  "remaining": qty}
            lines.append(review)
        if shipped_qty:
            raise ValueError(f"Order #{order_id}: packed line(s) {sorted(shipped_qty)} have "
                             f"nothing left to invoice. Correct the pack before shipping.")
        return lines

    tracking = str(shipping_data.get("tracking_number") or "").strip()
    for box in going:
        box["tracking"] = box.get("tracking") or tracking
    on_floor = [b for b in going if not b.get("parent_id")]          # a pallet's weight holds its boxes'
    # One save: the invoice, its shipped lines and its shipping record together — the
    # invoice's hooks run once, and the transfer check sees the lines (plan §14a.5).
    result = convert_record(actor, "order", order_id, "invoice", line_ids=list(shipped_qty),
                            contact_id=contact_id, take=take, stamp={"shipping": TransactionShipping(
                                status="shipped", carrier=str(shipping_data.get("carrier") or ""),
                                service=str(shipping_data.get("service") or ""), packages=going,
                                package_count=sum(1 for b in going if b.get("type") != "pallet"),
                                weight={"gross": round(sum(float(b.get("weight") or 0) for b in on_floor), 3)},
                                costs={"actual": float(shipping_data.get("freight_cost", 0) or 0)},
                                dt_shipped=_now_ms()).model_dump()})

    order = _get_order(order_id)            # its lines' remaining moved with the invoice
    gone = {b["id"] for b in going}
    keep_boxes(order, [b for b in boxes_of(order) if b["id"] not in gone])

    remaining_lines = sum(
        1 for line in _get_order_lines(order)
        if float(((getattr(line, "quantity", None) or {}).get("remaining", 0)) or 0) > 0)
    return {
        "invoice_id": result["invoice_id"],
        "invoice_ida": result.get("invoice_ida", ""),
        "boxes": sorted(gone, key=lambda i: (len(i), i)),
        "lines_shipped": len(shipped_lines),
        "lines_remaining": remaining_lines,
        "order_status": getattr(order, "status", ""),
    }


def get_shipment_status(order_id: int) -> Dict[str, Any]:
    """Show what has been shipped, what is pending.

    Returns:
        {
            total_lines, shipped_lines, pending_lines,
            shipments: [{invoice_id, tracking, carrier, dt_shipped}]
        }
    """
    order = _get_order(order_id)
    lines = _get_order_lines(order)

    total_lines = 0
    shipped_lines = 0
    pending_lines = 0

    for line in lines:
        qty_data = getattr(line, "quantity", None) or {}
        active = float(qty_data.get("active", 0) or 0)
        remaining = float(qty_data.get("remaining", 0) or 0)

        if active == 0:
            continue

        total_lines += 1
        if remaining == 0:
            shipped_lines += 1
        else:
            pending_lines += 1

    from .fulfillment_pack import boxes_of, shipments_of
    shipments = [{
        "invoice_id": invoice.pk,
        "invoice_ida": invoice.ida or "",
        "tracking": ", ".join(dict.fromkeys(b["tracking"] for b in boxes_of(invoice) if b.get("tracking"))),
        "carrier": invoice.shipping.get("carrier", ""),
        "dt_shipped": invoice.shipping.get("dt_shipped"),
    } for invoice in shipments_of(order)]

    return {
        "order_id": order_id,
        "order_ida": getattr(order, "ida", ""),
        "order_status": getattr(order, "status", ""),
        "total_lines": total_lines,
        "shipped_lines": shipped_lines,
        "pending_lines": pending_lines,
        "shipments": shipments,
    }
