"""Stock has one value: what its layers hold it at, landed (L4a-020, L4a-021)."""
from decimal import Decimal

import pytest

from apps.products.models import InventoryLayer, Item
from apps.products.models.warehouse import Warehouse
from apps.products.services.inventory.inventory_layers import consume_fifo
from apps.products.services.inventory.inventory_stacks import get_item_inventory_summary
from apps.products.services.inventory.inventory_velocity import get_inventory_velocity

pytestmark = pytest.mark.django_db


@pytest.fixture
def landed_item():
    """10 bought at 5 with 2 of freight each, 4 of them used; the item's own costs say other figures."""
    item = Item.objects.create(ida='LANDED', name='Landed', is_active=True,
                               quantity={'on_hand': 6, 'available': 6}, cost={'avg': 99, 'standard': 50})
    warehouse = Warehouse.objects.create(name='Main', code='MAIN')
    InventoryLayer.objects.create(item=item, warehouse=warehouse, quantity={'received': 10, 'issued': 4},
                                  cost={'unit_po': 5, 'freight': 2, 'landed': 7})
    return item


def test_the_summary_values_a_layer_at_what_it_leaves_at(landed_item):
    found = get_item_inventory_summary(landed_item.pk)
    assert (found['on_hand'], Decimal(found['total_value']), Decimal(found['weighted_avg_cost'])) == (6, 42, 7)
    taken = consume_fifo(landed_item.pk, Decimal('1'))
    assert Decimal(found['layers'][0]['unit_cost']) == Decimal(str(taken['layers'][0]['unit_cost']))


def test_the_velocity_report_values_stock_from_the_layers(landed_item):
    assert get_inventory_velocity()['summary']['total_inventory_value'] == 42
