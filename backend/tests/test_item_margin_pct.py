"""An item's margin_pct is its own: list price against the company's cost basis, the one
formula price_resolver uses on a line (readme 104 item 7: 0.00 on every item beside a price
and cost that imply 40%). Unknown when either side is unknown; never 0 for 'not computed'."""
from decimal import Decimal

import pytest

from apps.products.models import Item

pytestmark = pytest.mark.django_db


def test_margin_pct_derives_from_price_and_cost_on_save():
    item = Item.objects.create(ida='MARGIN-1', name='Margin one',
                               price={'base': '11.95'}, cost={'standard': '7.17'})
    assert Item.objects.get(pk=item.pk).margin_pct == Decimal('40.00')


def test_margin_pct_is_unknown_without_a_cost():
    item = Item.objects.create(ida='MARGIN-2', name='Margin two', price={'base': '11.95'})
    assert Item.objects.get(pk=item.pk).margin_pct is None


def test_margin_pct_follows_a_price_change():
    item = Item.objects.create(ida='MARGIN-3', name='Margin three',
                               price={'base': '10.00'}, cost={'standard': '5.00'})
    item.price = {**item.price, 'base': '20.00'}
    item.save()
    assert Item.objects.get(pk=item.pk).margin_pct == Decimal('75.00')


@pytest.fixture
def received(chart_of_accounts):
    """An item sold at 10.00 whose last cost was 4.00, and a receipt of it at 7.00."""
    from tests.test_deficit_fill import _item, _receive
    item = _item('4.00')
    item.price, item.cost = {**item.price, 'base': '10.00'}, {**item.cost, 'last': 4.0}
    item.save()
    assert Item.objects.get(pk=item.pk).margin_pct == Decimal('60.00')
    return item, _receive(item, 5, 7.0)


def test_margin_pct_follows_the_last_cost_a_receipt_moves(received):
    """It stayed at the cost before the receipt until a person saved the item (live test 2027-01-01)."""
    item, _receipt = received
    stored = Item.objects.get(pk=item.pk)
    assert (stored.cost['last'], stored.margin_pct) == (7.0, Decimal('30.00'))


def test_margin_pct_goes_back_with_the_cost_when_the_receipt_is_canceled(received):
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    item, receipt = received
    save_record(Actor.system(), {'status': 'canceled'}, model_key='receipt', record_id=receipt.pk)
    stored = Item.objects.get(pk=item.pk)
    assert (stored.cost['last'], stored.margin_pct) == (4.0, Decimal('60.00'))


def test_a_margin_too_large_to_store_does_not_stop_a_receipt(chart_of_accounts):
    from tests.test_deficit_fill import _item, _receive
    item = _item('0.01')
    Item.objects.filter(pk=item.pk).update(price={'base': '0.01'})
    _receive(item, 1, 500.0)
    stored = Item.objects.get(pk=item.pk)
    assert (stored.cost['last'], stored.margin_pct) == (500.0, None)
