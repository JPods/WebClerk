"""
Inventory Stacks / FIFO-LIFO Service — GAP-04

Each PO receiving creates a cost layer (InventoryLayer).
Invoice shipping consumes from layers in FIFO or LIFO order.
Tracks weighted average cost vs stack values for COGS accuracy.

All functions single-purpose. Called from wcapi/manage.
"""
from __future__ import annotations
from typing import Dict
from decimal import Decimal
from apps.products.models.inventory_layer import InventoryLayer


def get_item_inventory_summary(item_id: int, warehouse_id: int = None) -> Dict:
    """Get inventory summary for an item: what its layers hold, at each layer's landed cost.

    Returns: {item_id, on_hand, total_value, weighted_avg_cost, layer_count,
              layers: [{layer_id, qty_available, unit_cost, layer_value, dt_received, lot}]}
    """
    qs = InventoryLayer.objects.filter(
        item_id=item_id,
        )
    if warehouse_id:
        qs = qs.filter(warehouse_id=warehouse_id)

    layers = []
    total_on_hand = Decimal('0')
    total_value = Decimal('0')

    for layer in qs.order_by('dt_created'):
        available = layer.remaining_qty()
        if available <= 0:
            continue

        unit_cost = layer.unit_cost()               # landed: what the program removes when it sells
        layers.append({
            'layer_id': layer.pk,
            'qty_available': float(available),
            'unit_cost': str(unit_cost),
            'layer_value': str(unit_cost * available),
            'dt_received': layer.dt_created,
            'lot': layer.lot or '',
        })
        total_on_hand += available
        total_value += unit_cost * available

    weighted_avg = (total_value / total_on_hand) if total_on_hand > 0 else Decimal('0')

    return {
        'item_id': item_id,
        'on_hand': float(total_on_hand),
        'total_value': str(total_value),
        'weighted_avg_cost': str(weighted_avg),
        'layer_count': len(layers),
        'layers': layers,
    }
