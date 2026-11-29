"""The full `_manage` role table (security audit H1 row 9; the lead's rulings, 2026-11-29).

Every group is one named constant; an action not in any group stays open to the staff roles.
"""
import itertools

import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.views import manage_view as mv

pytestmark = pytest.mark.django_db

STAFF = ('admin', 'accounting', 'sales', 'production', 'warehouse', 'support', 'agent', 'rep')


def _client(role):
    user = Contact.objects.create(email=f'{role}-{Contact.objects.count()}@example.com', role=role, is_staff=True)
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _refused(client, action):
    r = client.post('/wcapi/_manage/', {'action': action, 'params': {}}, format='json')
    return r.status_code == 403 and 'role_required' in str(r.content), r


def test_every_named_action_exists_and_sits_in_one_group():
    names = [a for actions, _r, _k in mv._ACTION_GROUPS for a in actions]
    assert set(names) <= set(mv._ACTION_DISPATCH)
    assert len(names) == len(set(names)), 'an action is in two groups'


def test_the_rulings():
    roles = mv._ACTION_ROLES
    assert 'rep' not in roles['get_sales_by_customer_month'] and 'sales' in roles['get_sales_by_customer_month']
    assert 'rep' not in roles['export_vcards']
    assert 'agent' in roles['ship_order'] and 'rep' not in roles['ship_order']
    assert set(roles['create_carrier_shipment']) == {'superuser', 'admin', 'warehouse', 'sales', 'support'}
    assert 'production' in roles['send_email'] and 'production' not in roles['bulk_send']
    assert 'agent' in roles['answer_support_qa'] and 'agent' in roles['save_alice_observation']
    assert set(roles['merge_records']) == {'superuser', 'admin'}


# One action per group, every staff role: refused exactly when the group leaves the role out.
SAMPLES = [(next(iter(sorted(actions))), roles) for actions, roles, _k in mv._ACTION_GROUPS]


@pytest.mark.parametrize('action,roles', SAMPLES)
@pytest.mark.parametrize('role', STAFF)
def test_each_group_admits_its_roles_and_refuses_the_rest(action, roles, role):
    refused, response = _refused(_client(role), action)
    assert refused == (role not in roles), (action, role, response.content[:200])
    if refused:
        message = response.json()['message']
        assert all(r in message for r in roles if r != 'superuser')


@pytest.mark.parametrize('action', ['get_report_registry', 'save_ui_config', 'resolve_price',
                                    'get_open_backorders', 'get_dashboard_counts'])
def test_actions_in_no_group_stay_open_to_a_rep(action):
    refused, _r = _refused(_client('rep'), action)
    assert not refused
