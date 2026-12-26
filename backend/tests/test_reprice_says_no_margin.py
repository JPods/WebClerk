"""A repriced line's entry does not say whether the price is below our margin floor (Q628; review change 5).

Whether a price sits below the floor is our margin. price_resolver holds it back from a rep and an
agent pricing a line; the entry reprice_line builds carried it out again, by <line>~reprice, by
<document>~clone and in the message of the save that changes a document's customer.
"""
from unittest import mock

import pytest

from apps.orgs.models import OrgBase
from apps.products.models import Item
from apps.transactions.models import Order, OrderLine
from tests.command_roles import login, result, run, shipped_access  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def order(shipped_access):
    buyer = OrgBase.objects.create(company='Reprice Buyer', org_type='customer', is_active=True, security_level=1)
    item = Item.objects.create(name='Widget', ida='RP-1', price={'retail': 12.0}, security_level=1)
    doc = Order.objects.create(customer_id=buyer.pk, security_level=1, status='released', terms='N30',
                               attention='Pat')
    line = OrderLine.objects.create(order=doc, line_number=10, item={'item_id': item.pk, 'ida_item': 'RP-1'},
                                    item_fk=item, quantity={'active': 2}, price={'unit': 10.0, 'precision': 2})
    return doc, line


def _priced_below_the_floor():
    """Every line resolves to 12.00, a price below our floor."""
    return mock.patch('apps.products.services.price_resolver.resolve_price',
                      return_value=mock.Mock(price=12.0, resolved_by='retail', below_margin_floor=True))


@pytest.mark.parametrize('role', ['agent', 'sales'])
def test_reprice_answers_with_the_prices_and_no_word_on_the_floor(order, role):
    _doc, line = order
    with _priced_below_the_floor(), mock.patch('apps.products.services.price_resolver.flag_below_margin') as flagged:
        answer = result(run(login(role)[1], 'order_line', line.pk, 'reprice'))

    assert (answer['repriced'], answer['old'], answer['new'], answer['item']) == (True, 10.0, 12.0, 'RP-1')
    assert 'below_margin_floor' not in answer
    assert flagged.call_count == 1                      # the company is still told, by its Action


def test_a_clone_answers_with_what_it_repriced_and_no_word_on_the_floor(order):
    doc, _line = order
    with _priced_below_the_floor(), mock.patch('apps.products.services.price_resolver.flag_below_margin'):
        response = run(login('agent')[1], 'order', doc.pk, 'clone')

    answer = result(response)
    assert answer['lines_cloned'] == 1
    assert [(e['old'], e['new']) for e in answer['repriced']] == [(10.0, 12.0)]
    assert all(isinstance(m, str) for m in answer['messages'])
    assert 'below_margin_floor' not in response.content.decode()


def test_the_save_that_reprices_does_not_say_it_either(order):
    doc, _line = order
    other = OrgBase.objects.create(company='Second Buyer', org_type='customer', is_active=True, security_level=1)
    with _priced_below_the_floor(), mock.patch('apps.products.services.price_resolver.flag_below_margin'):
        response = login('agent')[1].put(f'/wcapi/order/{doc.pk}/', {'customer_id': other.pk}, format='json')

    assert response.status_code == 200, response.content
    assert '"repriced"' in response.content.decode()    # the form is still told what was repriced
    assert 'below_margin_floor' not in response.content.decode()
