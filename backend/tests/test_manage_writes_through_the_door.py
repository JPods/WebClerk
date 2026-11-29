"""`_manage` operations writes pass the door's record checks (security audit H1 row 9, 2026-11-29).

The handlers wrote with no Actor, so a role whose block could not edit orders, or whose scope
did not reach this order, still completed, packed and shipped it. Now each write names its
target, which must be a record the person acting sees and their role edits, within its edit
scope; the rows are locked for the action. Who acted comes from the login, never the client.
Item allocation runs as the item's own door command.
"""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.services import access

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


def _client(role, email=None):
    user = Contact.objects.create(email=email or f'{role}-{Contact.objects.count()}@example.com', role=role)
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _manage(client, action, **params):
    return client.post('/wcapi/_manage/', {'action': action, 'params': params}, format='json')


def _order(**kw):
    from apps.transactions.models import Order
    return Order.objects.create(security_level=1, **kw)


@pytest.mark.parametrize('action', ['complete_order', 'confirm_pack', 'ship_order', 'generate_pick_list',
                                    'spawn_workorder'])
def test_a_role_that_cannot_edit_orders_does_not_change_one(action):
    _grant('order', 'warehouse', {'view': ['id', 'status'], 'edit': [], 'scope': {}})
    order = _order()
    response = _manage(_client('warehouse'), action, order_id=order.pk, packed_lines=[], qty_fulfilled=1,
                       action_id=1, item_id=1)
    assert response.status_code == 403 and 'edit_not_permitted' in str(response.content), response.content


def test_an_order_outside_the_roles_scope_is_not_found():
    _grant('order', 'production', {'view': ['id', 'status'], 'edit': ['status'], 'scope': {'id': -1}})
    order = _order()
    response = _manage(_client('production'), 'complete_order', order_id=order.pk)
    assert response.status_code == 404, response.content


def test_an_edit_scope_holds():
    _grant('order', 'sales', {'view': ['id', 'status'], 'edit': ['status'], 'scope': {},
                              'edit_scope': {'id': -1}})
    order = _order()
    response = _manage(_client('sales'), 'confirm_pack', order_id=order.pk, packed_lines=[])
    assert response.status_code == 403 and 'edit_filter_denied' in str(response.content)


def test_a_role_that_edits_the_order_passes_the_door():
    _grant('order', 'warehouse', {'view': ['id', 'status'], 'edit': ['status'], 'scope': {}})
    order = _order()
    response = _manage(_client('warehouse'), 'generate_pick_list', order_id=order.pk)
    body = str(response.content)
    assert 'edit_not_permitted' not in body and 'not_found' not in body and 'role_required' not in body


def test_who_closed_it_is_the_login_not_the_client():
    from apps.transactions.models import Order
    _grant('order', 'sales', {'view': ['id', 'status'], 'edit': ['status'], 'scope': {}})
    order = _order(status='planned')
    response = _manage(_client('sales', 'real.person@example.com'), 'close_transaction',
                       model_name='order', id=order.pk, reason='done', acted_by='someone.else@example.com')
    assert response.status_code == 200, response.content
    assert 'someone.else' not in str(Order.objects.get(pk=order.pk).__dict__)
    assert 'real.person@example.com' in str(Order.objects.get(pk=order.pk).__dict__)


def test_allocation_is_the_items_door_command():
    from apps.products.models import Item
    _grant('item', 'warehouse', {'view': ['id', 'name'], 'edit': [], 'scope': {}})
    item = Item.objects.create(name='Bolt', security_level=1)
    response = _manage(_client('warehouse'), 'allocate_inventory', item_id=item.pk, qty=1)
    assert response.status_code == 403 and 'edit_not_permitted' in str(response.content), response.content


def test_cloning_needs_the_create_right():
    _grant('order', 'support', {'view': ['id', 'status'], 'edit': ['status'], 'scope': {}, 'create': False})
    order = _order()
    response = _manage(_client('support'), 'clone_record', model_name='order', record_id=order.pk)
    assert response.status_code == 403 and 'create_not_permitted' in str(response.content), response.content
