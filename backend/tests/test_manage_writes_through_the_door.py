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


@pytest.mark.parametrize('action', ['complete_order', 'generate_pick_list',
                                    'spawn_workorder'])
def test_a_role_that_cannot_edit_orders_does_not_change_one(action):
    _grant('order', 'warehouse', {'view': ['id', 'status'], 'edit': [], 'scope': {}})
    order = _order()
    response = _manage(_client('warehouse'), action, order_id=order.pk, qty_fulfilled=1,
                       action_id=1, item_id=1)
    assert response.status_code == 403 and 'edit_not_permitted' in str(response.content), response.content


def test_a_role_that_may_not_create_a_work_order_does_not_spawn_one():
    """Final review d: spawn_workorder made a work order without asking the create right."""
    from apps.transactions.models import WorkOrder
    _grant('order', 'production', {'view': ['@all'], 'edit': ['@all'], 'scope': {}})
    _grant('workorder', 'production', {'view': ['@all'], 'edit': ['@all'], 'scope': {}, 'create': False})
    from apps.products.models import Item
    order = _order()
    order.lines.create(line_number=10, item={'item_id': Item.objects.create(name='Made').pk}, quantity={'active': 1})
    refused = _manage(_client('production'), 'spawn_workorder', order_id=order.pk)
    assert refused.status_code == 403 and 'create_not_permitted' in str(refused.content), refused.content
    assert not WorkOrder.objects.filter(parent_model='order', parent_id=order.pk).exists()
    _grant('workorder', 'production', {'view': ['@all'], 'edit': ['@all'], 'scope': {}, 'create': True})
    made = _manage(_client('production'), 'spawn_workorder', order_id=order.pk)
    assert made.status_code == 200, made.content
    assert WorkOrder.objects.filter(parent_model='order', parent_id=order.pk).count() == 1


def test_an_order_outside_the_roles_scope_is_not_found():
    _grant('order', 'production', {'view': ['id', 'status'], 'edit': ['status'], 'scope': {'id': -1}})
    order = _order()
    response = _manage(_client('production'), 'complete_order', order_id=order.pk)
    assert response.status_code == 404, response.content


def test_an_edit_scope_holds():
    _grant('order', 'sales', {'view': ['id', 'status'], 'edit': ['status'], 'scope': {},
                              'edit_scope': {'id': -1}})
    order = _order()
    response = _manage(_client('sales'), 'generate_pick_list', order_id=order.pk)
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
                       model_name='order', id=order.pk, reason='done', status='canceled',
                       acted_by='someone.else@example.com')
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


# ── reassign_project: each action through the door (the lead, 2026-11-29) ──

def _project_and_actions(n=2):
    from apps.core.models import Action
    from apps.transactions.models.project import Project
    project = Project.objects.create(name='Target', security_level=1)
    actions = [Action.objects.create(action={'en': f'a{i}'}, security_level=1) for i in range(n)]
    return project, actions


def test_a_role_that_cannot_edit_actions_does_not_move_them():
    from apps.core.models import Action
    _grant('action', 'support', {'view': ['id', 'project_id'], 'edit': [], 'scope': {}})
    _grant('project', 'support', {'view': ['id', 'name'], 'edit': [], 'scope': {}})
    project, actions = _project_and_actions()
    response = _manage(_client('support'), 'reassign_project', action_ids=[a.pk for a in actions],
                       project_id=project.pk)
    assert response.status_code == 403 and 'edit_not_permitted' in str(response.content), response.content
    assert not Action.objects.filter(project_id=project.pk).exists()


def test_one_action_outside_the_scope_stops_the_whole_batch():
    from apps.core.models import Action
    project, actions = _project_and_actions()
    _grant('action', 'support', {'view': ['id', 'project_id', 'project_name'], 'edit': ['project_id', 'project_name'],
                                 'scope': {'id__in': [actions[0].pk]}})
    _grant('project', 'support', {'view': ['id', 'name'], 'edit': [], 'scope': {}})
    response = _manage(_client('support'), 'reassign_project', action_ids=[a.pk for a in actions],
                       project_id=project.pk)
    assert response.status_code == 404 and str(actions[1].pk) in response.json()['message'], response.content
    assert not Action.objects.filter(project_id=project.pk).exists()


def test_a_project_they_cannot_see_is_not_found():
    project, actions = _project_and_actions()
    _grant('action', 'support', {'view': ['id', 'project_id', 'project_name'], 'edit': ['project_id', 'project_name'], 'scope': {}})
    _grant('project', 'support', {'view': ['id', 'name'], 'edit': [], 'scope': {'id': -1}})
    response = _manage(_client('support'), 'reassign_project', action_ids=[a.pk for a in actions],
                       project_id=project.pk)
    assert response.status_code == 404, response.content


def test_actions_they_may_edit_move():
    from apps.core.models import Action
    project, actions = _project_and_actions()
    _grant('action', 'support', {'view': ['id', 'project_id', 'project_name'], 'edit': ['project_id', 'project_name'], 'scope': {}})
    _grant('project', 'support', {'view': ['id', 'name'], 'edit': [], 'scope': {}})
    response = _manage(_client('support'), 'reassign_project', action_ids=[a.pk for a in actions],
                       project_id=project.pk)
    assert response.status_code == 200, response.content
    assert Action.objects.filter(project_id=project.pk).count() == 2


# ── every _manage action runs as the person acting (2026-11-30) ──────────

def test_a_directly_called_service_writes_its_audit_row_as_the_person():
    """journalize_selected calls its service directly, not through a door command."""
    from unittest import mock
    from apps.core.models.log import Log
    from apps.core.services.door import acting_actor
    seen = {}

    def fake_post_selected(actor, model, ids, options, period=None):
        seen['acting'] = acting_actor()
        Log.write('audit', 'probe', model_name='invoice', record_id=1)
        return {'posted': 0}

    with mock.patch('apps.accounts.services.journalize_report.post_selected', fake_post_selected):
        response = _manage(_client('admin', 'acting.person@example.com'), 'journalize_selected', model='invoice', ids=[])
    assert response.status_code == 200, response.content
    person = Contact.objects.get(email='acting.person@example.com')
    assert seen['acting'] is not None and seen['acting'].user_id == person.pk
    assert Log.objects.get(purpose='audit', action='probe').user_id == person.pk


def test_approve_small_sting_writes_as_the_person():
    from unittest import mock
    from apps.core.services.door import acting_actor
    seen = {}

    def fake(actor, **kwargs):
        seen['acting'] = acting_actor()
        return {'ok': True}

    with mock.patch('apps.accounts.services.small_sting.approve_small_sting', fake):
        response = _manage(_client('admin', 'sting.person@example.com'), 'approve_small_sting', action_id=1)
    person = Contact.objects.get(email='sting.person@example.com')
    assert seen.get('acting') is not None and seen['acting'].user_id == person.pk, response.content


def test_no_one_signed_in_means_no_acting_person():
    from apps.core.services.door import acting_actor
    from apps.core.views.manage_view import _acting_as
    with _acting_as({'_acting_user_id': None}):
        assert acting_actor() is None
