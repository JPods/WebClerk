"""order~complete and order~ship are door commands (Bill, 2026-11-29).

The same sequence as every command: authorize (visible, role edits, edit scope), lock, the code
and user hooks before and after, the write, the audit Log (the change report). `_manage`
complete_order and ship_order call them and hold no logic.
"""
from unittest import mock

import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.models.log import Log
from apps.core.services import access
from apps.transactions.behaviours import OrderBehaviour

pytestmark = pytest.mark.django_db


def _grant(model_key, role, block):
    from apps.core.models.setting import Setting
    setting = Setting.objects.filter(purpose='wc:model', parent_model=model_key).first()
    config = dict(setting.config or {})
    acc = dict(config.get('access') or {})
    acc['roles'] = {**(acc.get('roles') or {}), role: block}
    config['access'] = acc
    setting.config = config
    setting.save(update_fields=['config'])
    access.clear_cache()


def _client(role='admin'):
    user = Contact.objects.create(email=f'{role}-{Contact.objects.count()}@example.com', role=role)
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _order(**kw):
    from apps.transactions.models import Order
    return Order.objects.create(security_level=1, status='released', **kw)


def test_order_complete_through_the_rest_address_fires_the_hooks_and_writes_the_change_report():
    order = _order()
    with mock.patch.object(OrderBehaviour, 'before_complete', create=True) as before, \
         mock.patch.object(OrderBehaviour, 'after_complete', create=True) as after:
        response = _client().post(f'/wcapi/order/{order.pk}/complete/', {}, format='json')
    assert response.status_code == 200, response.content
    order.refresh_from_db()
    assert order.status == 'complete'
    assert before.call_count == 1 and after.call_count == 1
    assert before.call_args.args[0].verb == 'complete' and before.call_args.args[0].obj.pk == order.pk
    audit = Log.objects.filter(purpose='audit', model_name__iexact='order', record_id=order.pk).order_by('-pk').first()
    assert audit is not None and 'status' in str(audit.config)


def test_manage_complete_order_is_the_same_command():
    order = _order()
    with mock.patch.object(OrderBehaviour, 'before_complete', create=True) as before:
        response = _client().post('/wcapi/_manage/', {'action': 'complete_order', 'params': {'order_id': order.pk}},
                                  format='json')
    assert response.status_code == 200, response.content
    assert before.call_count == 1
    order.refresh_from_db()
    assert order.status == 'complete'


def test_the_edit_scope_holds_for_a_command():
    _grant('order', 'sales', {'view': ['id', 'status'], 'edit': ['status'], 'scope': {}, 'edit_scope': {'id': -1}})
    order = _order()
    response = _client('sales').post(f'/wcapi/order/{order.pk}/complete/', {}, format='json')
    assert response.status_code == 403 and 'edit_filter_denied' in str(response.content)
    order.refresh_from_db()
    assert order.status == 'released'


def test_order_ship_runs_as_the_person_acting_with_its_hooks():
    order = _order()
    with mock.patch('apps.transactions.services.fulfillment.fulfillment_ship.ship_order',
                    return_value={'invoice_id': 9, 'shipped': True}) as ship, \
         mock.patch.object(OrderBehaviour, 'before_ship', create=True) as before, \
         mock.patch.object(OrderBehaviour, 'after_ship', create=True) as after:
        response = _client().post('/wcapi/_manage/', {'action': 'ship_order', 'params': {
            'order_id': order.pk, 'shipping_data': {'carrier': 'demo'}}}, format='json')
    assert response.status_code == 200, response.content
    assert before.call_count == 1 and after.call_count == 1
    args, kwargs = ship.call_args
    assert args[0] == order.pk and args[1] == {'carrier': 'demo'} and kwargs['actor'].user_id is not None


def test_a_role_that_cannot_edit_orders_does_not_ship():
    _grant('order', 'warehouse', {'view': ['id', 'status'], 'edit': [], 'scope': {}})
    order = _order()
    with mock.patch('apps.transactions.services.fulfillment.fulfillment_ship.ship_order') as ship:
        response = _client('warehouse').post(f'/wcapi/order/{order.pk}/ship/', {}, format='json')
    assert response.status_code == 403 and not ship.called
