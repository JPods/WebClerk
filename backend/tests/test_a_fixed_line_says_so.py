"""A fixed line's refusal reaches the person in its own words (L2a-024): it was a ValueError, which the save
answered as "Invalid field values"."""
import pytest

from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.transactions.models import Order, OrderLine

pytestmark = pytest.mark.django_db


def test_the_price_of_a_fixed_line_is_refused_with_coaching():
    order = Order.objects.create()
    line = OrderLine.objects.create(order=order, quantity={'active': 1, 'is_fixed': True}, price={'unit': 10})
    with pytest.raises(Refused) as refused:
        save_record(Actor.system(), {'id': order.pk, 'lines': [{'id': line.pk, 'price': {'unit': 12}}]}, model_key='order')
    said = refused.value
    assert (said.status, said.code, said.details['fields']) == (409, 'line_fixed', ['price.unit'])
    assert 'Clear quantity.is_fixed first' in said.message
