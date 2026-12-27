"""
Shipping / Packing Workflow Service
====================================

Pick list generation and shipment status. Packing is fulfillment_pack.py; the invoice of what was packed is
order~to_invoice's, so inventory, commission and links are handled by the ONE PATH.

  - Partial shipments create one invoice per shipment.
  - What went in which package, with its tracking and weight, is a Package record (packages.py).
  - All datetimes are UTC (Axiom 14).
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from django.apps import apps as dj_apps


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
    from .fulfillment_pack import _lines_by_id, left_to_pack
    from .packages import OPEN, quantities_in, standing
    aside = quantities_in(standing(order_id=order.pk, status=OPEN))
    lines = _lines_by_id(order).values()
    pick_list = []

    for line in lines:
        to_pick = left_to_pack(line, aside)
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
    """{order line id: quantity} packed in the order's last shipment, for its packing slip (Bill,
    2026-12-18, Q314). Empty when nothing was packed."""
    from .packages import quantities_in, standing
    shipped = standing(order_id=order.pk, invoice_id__gt=0)
    last = shipped.order_by('-invoice_id').first()
    return quantities_in(shipped.filter(invoice_id=last.invoice_id)) if last else {}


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

    from .packages import standing
    by_invoice: Dict[int, list] = {}
    for package in standing(order_id=order.pk, invoice_id__gt=0).order_by("invoice_id", "pk"):
        by_invoice.setdefault(package.invoice_id, []).append(package)
    idas = dict(dj_apps.get_model("transactions", "Invoice").objects.filter(pk__in=by_invoice).values_list("pk", "ida"))
    shipments = [{
        "invoice_id": pk,
        "invoice_ida": idas.get(pk) or "",
        "tracking": ", ".join(dict.fromkeys(p.tracking for p in packages if p.tracking)),
        "carrier": ", ".join(dict.fromkeys(p.carrier for p in packages if p.carrier)),
        "dt_shipped": max(p.dt_shipped for p in packages) or None,
    } for pk, packages in by_invoice.items()]

    return {
        "order_id": order_id,
        "order_ida": getattr(order, "ida", ""),
        "order_status": getattr(order, "status", ""),
        "total_lines": total_lines,
        "shipped_lines": shipped_lines,
        "pending_lines": pending_lines,
        "shipments": shipments,
    }
