"""order~complete with open lines: refused with what completing would do, forced only when the
caller confirms the count it saw (Bill, 2026-11-29: "a 2 level confirm that the order will be
forced to drive open lines to zero")."""
from unittest import mock

import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.models.action import Action
from apps.core.models.log import Log

pytestmark = pytest.mark.django_db


@pytest.fixture
def order():
    from apps.orgs.models import Customer
    from apps.products.models import Item
    from apps.transactions.models import Order, OrderLine, Purchase
    customer = Customer.objects.create(company='Open Lines Co')
    widget = Item.objects.create(name='Widget', ida='W-1', quantity={'on_hand': 100, 'on_so': 0, 'allocated': 0})
    gadget = Item.objects.create(name='Gadget', ida='G-1', quantity={'on_hand': 100, 'on_so': 0, 'allocated': 0})
    order = Order.objects.create(customer_id=customer.pk, security_level=1, status='released')
    one = OrderLine.objects.create(order=order, line_number=1, item={'item_id': widget.pk, 'ida': 'W-1'},
                                   quantity={'active': 5}, price={'unit': 10.0, 'precision': 2})
    two = OrderLine.objects.create(order=order, line_number=2, item={'item_id': gadget.pk, 'ida': 'G-1'},
                                   quantity={'active': 3}, price={'unit': 4.0, 'precision': 2})
    OrderLine.objects.create(order=order, line_number=3, item={'item_id': gadget.pk, 'ida': 'G-1'},
                             quantity={'active': 2, 'is_complete': True}, price={'unit': 4.0, 'precision': 2})
    backorder = Action.objects.create(project_ida='backorders', status='open', action={'en': 'Backorder: 5'},
                                      metadata={'order_line_id': one.pk, 'qty_backordered': 5, 'qty_fulfilled': 0})
    order.metadata = {**(order.metadata or {}), 'shipping': {'packed_lines': [{'line_id': two.pk, 'qty_packed': 3}]}}
    order.save(update_fields=['metadata'])
    po = Purchase.objects.create(parent_model='order', parent_id=order.pk, status='released', security_level=1)
    widget.refresh_from_db(); gadget.refresh_from_db()
    return order, one, two, widget, gadget, backorder, po


def _client(role='admin'):
    user = Contact.objects.create(email=f'{role}-{Contact.objects.count()}@example.com', role=role)
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _complete(client, order, **payload):
    return client.post(f'/wcapi/order/{order.pk}/complete/', payload, format='json')


def test_with_open_lines_it_refuses_and_says_what_completing_does(order):
    o, one, two, widget, gadget, backorder, po = order
    response = _complete(_client(), o)
    assert response.status_code == 409, response.content
    body = response.json()
    assert body['error']['code'] == 'open_lines'
    found = body['error']
    assert found['open_line_count'] == 2 and [l['line_id'] for l in found['open_lines']] == [one.pk, two.pk]
    assert found['open_lines'][0]['backorders'] == [{'id': backorder.pk, 'qty_remaining': 5.0}]
    assert found['packed_not_shipped'][0]['line_id'] == two.pk and found['packed_not_shipped'][0]['packed'] == 3
    assert found['value'] == 62.0 and 'canceled' in found['completing_does']
    assert found['made_from_left_open'] == [{'model': 'purchase', 'id': po.pk, 'ida': po.ida, 'status': 'released'}]
    o.refresh_from_db()
    assert o.status == 'released'


def test_a_wrong_count_is_refused(order):
    o = order[0]
    response = _complete(_client(), o, confirm_open_lines=1)
    assert response.status_code == 409 and response.json()['error']['code'] == 'count_changed'


def test_confirmed_it_cancels_releases_closes_backorders_and_nothing_else_moves(order):
    o, one, two, widget, gadget, backorder, po = order
    before = {i.pk: dict(i.quantity) for i in (widget, gadget)}
    with mock.patch('apps.transactions.behaviours.OrderBehaviour.before_complete', create=True) as hook_before, \
         mock.patch('apps.transactions.behaviours.OrderBehaviour.after_complete', create=True) as hook_after:
        response = _complete(_client(), o, confirm_open_lines=2)
    assert response.status_code == 200, response.content
    assert hook_before.call_count == 1 and hook_after.call_count == 1
    widget.refresh_from_db(); gadget.refresh_from_db(); o.refresh_from_db(); backorder.refresh_from_db(); po.refresh_from_db()
    assert widget.quantity['on_so'] == before[widget.pk]['on_so'] - 5
    assert gadget.quantity['on_so'] == before[gadget.pk]['on_so'] - 3
    for item in (widget, gadget):                      # nothing else moved
        assert {k: v for k, v in item.quantity.items() if k != 'on_so'} == \
            {k: v for k, v in before[item.pk].items() if k != 'on_so'}
    assert o.status == 'complete' and backorder.status == 'canceled' and po.status == 'released'
    closed = o.metadata['closed']
    assert closed['value_canceled'] == 62.0 and {l['line_id']: l['canceled'] for l in closed['lines']} == {one.pk: 5.0, two.pk: 3.0}
    assert Log.objects.filter(purpose='audit', model_name__iexact='order', record_id=o.pk).exists()
    assert Log.objects.filter(purpose='audit', model_name__iexact='action', record_id=backorder.pk).exists()


def test_completing_again_is_a_no_op(order):
    o, _one, _two, widget = order[:4]
    client = _client()
    _complete(client, o, confirm_open_lines=2)
    widget.refresh_from_db()
    on_so = widget.quantity['on_so']
    again = _complete(client, o)
    assert again.status_code == 200
    widget.refresh_from_db()
    assert widget.quantity['on_so'] == on_so


def test_with_nothing_open_it_completes_at_once():
    from apps.transactions.models import Order
    o = Order.objects.create(security_level=1, status='released')
    assert _complete(_client(), o).status_code == 200
    o.refresh_from_db()
    assert o.status == 'complete'


def test_edit_scope_refuses_before_any_line_is_shown(order):
    from tests.test_order_commands import _grant
    o = order[0]
    _grant('order', 'sales', {'view': ['id', 'status'], 'edit': ['status'], 'scope': {}, 'edit_scope': {'id': -1}})
    response = _complete(_client('sales'), o)
    assert response.status_code == 403 and 'open_lines' not in str(response.content)


def test_manage_passes_the_confirmation_through(order):
    o = order[0]
    client = _client()
    refused = client.post('/wcapi/_manage/', {'action': 'complete_order', 'params': {'order_id': o.pk}}, format='json')
    assert refused.status_code == 409
    done = client.post('/wcapi/_manage/', {'action': 'complete_order',
                                           'params': {'order_id': o.pk, 'confirm_open_lines': 2}}, format='json')
    assert done.status_code == 200, done.content
