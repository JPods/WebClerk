"""A discount on a line's cost is stored and taken off (L2a-021; Bill, Q555)."""
import pytest

from apps.core.services.door import Actor
from apps.core.services.verbs import run_command
from apps.orgs.models import Vendor
from apps.products.models import Item, Warehouse
from apps.transactions.models import Order, OrderLine, Purchase, PurchaseLine, ReceiptLine

pytestmark = pytest.mark.django_db


def _purchase(qty, **cost):
    Warehouse.objects.get_or_create(code='MAIN', defaults={'name': 'Main', 'is_active': True})
    vendor = Vendor.objects.create(company='Discounting Vendor', is_active=True)
    item = Item.objects.create(name='Widget', quantity={'on_hand': 0, 'on_po': 0, 'on_rc': 0, 'allocated': 0, 'available': 0})
    po = Purchase.objects.create(vendor_id=vendor.pk)
    line = PurchaseLine.objects.create(purchase=po, item_fk=item, item={'item_id': item.pk, 'description': item.name},
                                       quantity={'active': qty, 'staged': qty}, cost={'precision': 2, **cost})
    line.refresh_from_db()
    po.refresh_from_db()
    return po, line


def _receive(po, line, qty):
    run_command(Actor.system(), 'to_receipt', 'purchase', po.pk, {'lines': [{'line_id': line.pk, 'qty': qty}]})
    return ReceiptLine.objects.order_by('-pk').first()


@pytest.mark.parametrize('discount, total', [({'discount_percent': 10}, 90.0), ({'discount_amount': 5}, 95.0)])
def test_a_purchase_line_keeps_it_and_the_total_is_discounted(discount, total):
    po, line = _purchase(1, unit=100.0, **discount)
    (key, value), = discount.items()
    assert line.cost[key] == value
    assert po.totals['total'] == total
    line.save()                                  # and again on a later save
    line.refresh_from_db()
    assert line.cost[key] == value


def test_the_layer_is_carried_at_the_discounted_cost():
    po, line = _purchase(10, unit=4.0, discount_percent=10)
    received = _receive(po, line, 10)
    assert received.cost['discount_percent'] == 10
    assert received.totals['amount'] == 36.0
    assert received.inventory_layer.cost['unit_po'] == 3.6


def test_a_flat_discount_is_shared_by_partial_receipts_never_repeated():
    po, line = _purchase(3, unit=5.0, discount_amount=1.0)
    shares = [_receive(po, line, 1).cost['discount_amount'] for _ in range(3)]
    assert shares == [0.33, 0.33, 0.34]


def test_a_sell_lines_margin_counts_it():
    order = Order.objects.create(finance={'sales_tax_rate': 0})
    OrderLine.objects.create(order=order, quantity={'active': 1}, price={'unit': 100.0, 'precision': 2},
                             cost={'unit': 50.0, 'discount_percent': 10, 'precision': 2})
    order.refresh_from_db()
    assert (order.totals['cost'], order.totals['margin']) == (45.0, 55.0)


@pytest.mark.parametrize('discount', [{'discount_percent': 10}, {'discount_amount': 20}])
def test_a_purchase_made_from_an_order_does_not_take_the_sell_lines_discount(discount):
    Warehouse.objects.get_or_create(code='MAIN', defaults={'name': 'Main', 'is_active': True})
    vendor = Vendor.objects.create(company='Mill', is_active=True)
    item = Item.objects.create(name='Widget', cost={'standard': 45, 'last': 45, 'avg': 45}, vendor_id=vendor.pk)
    order = Order.objects.create(finance={'sales_tax_rate': 0})
    OrderLine.objects.create(order=order, item_fk=item, item={'item_id': item.pk, 'description': 'Widget'}, quantity={'active': 10},
                             price={'unit': 100.0}, cost={'unit': 45.0, **discount})
    run_command(Actor.system(), 'to_purchase', 'order', order.pk, {'vendor_id': vendor.pk})
    assert Purchase.objects.latest('pk').totals['total'] == 450.0


@pytest.mark.parametrize('discount, first, second', [({'discount_percent': 10}, 180.0, 270.0),
                                                     ({'discount_amount': 50}, 180.0, 270.0)])
def test_a_receipt_line_sent_without_a_cost_takes_the_purchases_discount(discount, first, second):
    from apps.core.services.save import save_record
    po, line = _purchase(10, unit=50.0, **discount)
    assert po.totals['total'] == 450.0
    for quantity, total in ((4, first), (6, second)):
        made = save_record(Actor.system(), {'vendor': po.vendor_id, 'lines': [{
            'item': {'item_id': line.item_fk_id}, 'quantity': {'active': quantity, 'staged': quantity},
            'warehouse': Warehouse.objects.get(code='MAIN').pk, 'refs': {'source': {'purchase_line_id': line.pk}}}]}, model_key='receipt').obj
        made.refresh_from_db()
        assert made.totals['total'] == total


def test_a_cost_the_person_typed_on_a_receipt_line_stands():
    from apps.core.services.save import save_record
    po, line = _purchase(10, unit=50.0, discount_percent=10)
    made = save_record(Actor.system(), {'vendor': po.vendor_id, 'lines': [{
        'item': {'item_id': line.item_fk_id}, 'quantity': {'active': 10}, 'cost': {'unit': 48},
        'warehouse': Warehouse.objects.get(code='MAIN').pk, 'refs': {'source': {'purchase_line_id': line.pk}}}]}, model_key='receipt').obj
    made.refresh_from_db()
    assert made.totals['total'] == 480.0
