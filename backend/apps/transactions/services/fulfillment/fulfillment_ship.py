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
    from .fulfillment_pack import _lines_by_id, boxes_of, left_to_pack, quantities_in
    lines = _lines_by_id(order).values()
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


def _shipping(boxes: List[dict], held: Dict[str, Any]) -> Dict[str, Any]:
    """An invoice's shipping block with these boxes; what was recorded on it stays."""
    on_floor = [b for b in boxes if not b.get("parent_id")]          # a pallet's weight holds its boxes'
    return {**held, "packages": boxes, "package_count": sum(1 for b in boxes if b.get("type") != "pallet"),
            "weight": {**(held.get("weight") or {}), "gross": round(sum(float(b.get("weight") or 0) for b in on_floor), 3)}}


@transaction.atomic
def invoice_boxes(order, invoice, boxes: List[dict], *, actor) -> Dict[str, Any]:
    """Make the order's packing invoice hold exactly these boxes: made, extended, cut or deleted.

    The one path from boxes to an invoice (Bill, 2026-12-26, Q727). Lines come from the order through
    the one conversion engine, carrying price, tax, terms and rep like any order→invoice (Bill,
    2026-09-23, gap 4); the server works out the totals. ``invoice`` None makes one. With no box left
    the invoice goes, as the server's own act: undoing a box is the packer's, whose role need not
    delete invoices. Boxes waiting on the order are among ``boxes``, and leave the order here.

    Returns {invoice_id, invoice_ida, messages}; the id is None when the invoice went.
    """
    from apps.core.services.delete import delete_record
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    from apps.transactions.services.convert.convert import convert_record, order_lines_for_invoice

    from .fulfillment_pack import boxes_of, keep_boxes, quantities_in, refuse_not_owed

    boxes = copy.deepcopy(boxes)
    wanted = quantities_in(boxes)
    if invoice is not None and not boxes:
        keep_boxes(invoice, [])                          # undone: none goes back to the order
        delete_record(Actor.system(source="command"), "invoice", invoice.pk)
        order.refresh_from_db()
        return {"invoice_id": None, "invoice_ida": "", "messages": []}

    was_packed = quantities_in(boxes_of(invoice)) if invoice is not None else {}
    held = {}
    for line in invoice.lines.all() if invoice is not None else ():
        source_id = ((line.refs or {}).get("source") or {}).get("order_line_id")
        if source_id and (int(source_id) in was_packed or int(source_id) in wanted):
            held.setdefault(int(source_id), line)
    refuse_not_owed(order, boxes, {pk: float((l.quantity or {}).get("active") or 0) for pk, l in held.items()})

    def at_packed(lines):
        """The engine's lines of what is in the boxes, each at its packed quantity."""
        kept = []
        for line in lines:
            quantity = wanted.get(line["refs"]["source"]["order_line_id"])
            if quantity:
                line["quantity"] = {**line["quantity"], "active": quantity, "staged": quantity, "remaining": quantity}
                kept.append(line)
        return kept

    if invoice is None:
        result = convert_record(actor, "order", order.pk, "invoice", line_ids=list(wanted), take=at_packed,
                                stamp={"shipping": _shipping(boxes, TransactionShipping().model_dump())})
        made = {"invoice_id": result["invoice_id"], "invoice_ida": result.get("invoice_ida", ""),
                "messages": result.get("messages") or []}
    else:
        lines = at_packed(order_lines_for_invoice(order, [pk for pk in wanted if pk not in held]))
        for source_id, line in held.items():
            quantity = wanted.get(source_id, 0)
            if not quantity:
                lines.append({"id": line.pk, "_delete": True})
            elif quantity != float((line.quantity or {}).get("active") or 0):
                lines.append({"id": line.pk, "_dirty": True,
                              "quantity": {"active": quantity, "staged": quantity, "remaining": quantity}})
        saved = save_record(actor, {"id": invoice.pk}, model_key="invoice", server_set={
            "shipping": _shipping(boxes, invoice.shipping or {}), **({"lines": lines} if lines else {})})
        made = {"invoice_id": invoice.pk, "invoice_ida": saved.obj.ida or "", "messages": list(saved.messages or [])}

    order.refresh_from_db()                              # its lines' remaining and links moved with the invoice
    if boxes_of(order):
        keep_boxes(order, [])
    return made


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
