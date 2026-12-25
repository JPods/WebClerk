"""Every `_manage` action belongs to a role group, and one that does not is admin's alone (audit
R-011; Bill, 2026-12-25, Q565). 69 of the 167 were in no group and every staff role ran them."""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.services.access import STAFF_ROLES
from apps.core.views import manage_view as mv

pytestmark = pytest.mark.django_db

ADMIN_ONLY = sorted(a for a, roles in mv._ACTION_ROLES.items() if set(roles) == {'superuser', 'admin'})
NOT_ADMIN = [r for r in STAFF_ROLES if r not in ('superuser', 'admin')]


def _client(role):
    client = APIClient()
    client.force_authenticate(user=Contact.objects.create(
        email=f'{role}-{Contact.objects.count()}@example.com', role=role, is_staff=role in STAFF_ROLES))
    return client


def _run(client, action, params=None):
    return client.post('/wcapi/_manage/', {'action': action, 'params': params or {}}, format='json')


@pytest.mark.parametrize('action', sorted(mv._ACTION_DISPATCH))
def test_every_registered_action_has_one_group(action):
    groups = [kind for actions, _roles, kind in mv._ACTION_GROUPS if action in actions]
    assert len(groups) == 1, f'{action} is in {groups or "no role group: give it one in manage_view.py"}'


def test_an_action_in_no_group_runs_for_admin_and_superuser_alone(monkeypatch):
    ran = []
    monkeypatch.setitem(mv._ACTION_DISPATCH, 'zz_no_group', lambda p: ran.append(p['_acted_by']) or {})
    for role in NOT_ADMIN:
        response = _run(_client(role), 'zz_no_group')
        assert response.status_code == 403, role
        assert response.json()['error']['code'] == 'role_required'
    assert ran == []
    assert _run(_client('admin'), 'zz_no_group').status_code == 200
    superuser = APIClient()
    superuser.force_authenticate(user=Contact.objects.create(email='su@example.com', is_superuser=True))
    assert _run(superuser, 'zz_no_group').status_code == 200
    assert len(ran) == 2


def test_a_name_that_is_no_action_says_so():
    response = _run(_client('sales'), 'zz_not_an_action')
    assert response.status_code == 400 and response.json()['error']['code'] == 'unknown_action'


@pytest.mark.parametrize('role', ['rep', 'agent', 'customer'])
def test_an_admin_action_is_refused_to_outsiders_and_agents(role, monkeypatch):
    ran = []
    for action in ADMIN_ONLY:
        monkeypatch.setitem(mv._ACTION_DISPATCH, action, lambda p, a=action: ran.append(a))
    client = _client(role)
    answers = {action: _run(client, action).status_code for action in ADMIN_ONLY}
    assert len(answers) > 40
    assert {a: s for a, s in answers.items() if s != 403} == {} and ran == []


@pytest.mark.parametrize('role', ['rep', 'agent'])
@pytest.mark.parametrize('action', ['get_inventory_summary', 'get_velocity_report', 'get_item_summary',
                                    'get_item_inventory_summary', 'get_flight_transactions'])
def test_company_cost_and_stock_value_are_for_employees(role, action):
    assert _run(_client(role), action).status_code == 403


@pytest.mark.parametrize('role', sorted(set(STAFF_ROLES) - {'superuser'}))
@pytest.mark.parametrize('action', sorted(mv.STAFF_SCREEN_ACTIONS))
def test_what_every_staff_screen_calls_stays_open_to_staff(role, action, monkeypatch):
    monkeypatch.setitem(mv._ACTION_DISPATCH, action, lambda p: {})
    assert _run(_client(role), action).status_code == 200
