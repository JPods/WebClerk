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
                    return_value={'invoice_id': 9, 'lines_shipped': 1}) as ship, \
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


# ── order~pack and order~pick ─────────────────────────────────────────────

def _order_with_line():
    from apps.products.models import Item
    from apps.transactions.models import OrderLine
    order = _order()
    item = Item.objects.create(name='Bolt')
    line = OrderLine.objects.create(order=order, item_fk=item, item={'item_id': item.pk}, quantity={'active': 3})
    return order, line


def test_order_pack_records_the_packed_lines_with_its_hooks_and_change_report():
    order, line = _order_with_line()
    with mock.patch.object(OrderBehaviour, 'before_pack', create=True) as before, \
         mock.patch.object(OrderBehaviour, 'after_pack', create=True) as after:
        response = _client().post(f'/wcapi/order/{order.pk}/pack/',
                                  {'packed_lines': [{'line_id': line.pk, 'qty_packed': 2}]}, format='json')
    assert response.status_code == 200, response.content
    assert before.call_count == 1 and after.call_count == 1
    order.refresh_from_db()
    assert [p['line_id'] for p in order.metadata['shipping']['packed_lines']] == [line.pk]
    assert Log.objects.filter(purpose='audit', model_name__iexact='order', record_id=order.pk).exists()


def test_order_pick_lists_the_lines_writes_nothing_and_fires_its_hooks():
    order, _line = _order_with_line()
    before_version = order.version
    with mock.patch.object(OrderBehaviour, 'before_pick', create=True) as before:
        response = _client().post(f'/wcapi/order/{order.pk}/pick/', {}, format='json')
    assert response.status_code == 200, response.content
    assert before.call_count == 1 and isinstance(response.json()['data']['result']['lines'], list)
    order.refresh_from_db()
    assert order.version == before_version


def test_manage_pick_and_pack_are_thin_callers_with_the_same_answers():
    order, line = _order_with_line()
    client = _client()
    pick = client.post('/wcapi/_manage/', {'action': 'generate_pick_list', 'params': {'order_id': order.pk}},
                       format='json')
    assert pick.status_code == 200 and isinstance(pick.json()['data'], list)
    pack = client.post('/wcapi/_manage/', {'action': 'confirm_pack', 'params': {
        'order_id': order.pk, 'packed_lines': [{'line_id': line.pk, 'qty_packed': 1}]}}, format='json')
    assert pack.status_code == 200 and pack.json()['data']['lines_packed'] == 1


def test_a_role_that_cannot_edit_orders_does_not_pack():
    _grant('order', 'warehouse', {'view': ['id', 'status'], 'edit': [], 'scope': {}})
    order, line = _order_with_line()
    response = _client('warehouse').post(f'/wcapi/order/{order.pk}/pack/',
                                         {'packed_lines': [{'line_id': line.pk, 'qty_packed': 1}]}, format='json')
    assert response.status_code == 403
