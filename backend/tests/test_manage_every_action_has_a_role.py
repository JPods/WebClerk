"""Every `_manage` action belongs to a role group, and one that does not is admin's alone (audit
R-011; Bill, 2026-12-25, Q565). 69 of the 167 were in no group and every staff role ran them.

The agent inbox (S2-108, Q629): employees read this installation's messages and no other's; nobody
edits; what is sent names the signed-in sender."""
import pytest
from django.db import connection as db
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.services.access import EMPLOYEE_ROLES, STAFF_ROLES
from apps.core.views import manage_view as mv
from tests.test_copy_isolation import bus  # noqa: F401  the bus of the test's own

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


# ── the agent inbox ──────────────────────────────────────────────────

@pytest.mark.parametrize('role', ['rep', 'agent', 'customer'])
def test_the_agent_inbox_is_refused_outside_the_employees(role):
    assert _run(_client(role), 'check_agent_inbox', {'agent': 'alice'}).status_code == 403


def _put(subject, context):
    with db.cursor() as cur:
        cur.execute("INSERT INTO agent_messages (from_agent, to_agent, subject, context) "
                    "VALUES ('wc3', 'alice', %s, %s)", [subject, context])


@pytest.mark.django_db(transaction=True)
def test_an_employee_reads_this_installations_messages_and_changes_none(bus):  # noqa: F811
    from apps.core.services.agent_bus import send_to_bus
    assert send_to_bus('wc3', 'alice', 'ours')['success']
    _put('theirs', '{"database": "another-installation/commerce_expert"}')
    _put('unmarked', '{}')
    role = next(r for r in EMPLOYEE_ROLES if r == 'sales')
    response = _run(_client(role), 'check_agent_inbox', {'agent': 'alice'})
    assert response.status_code == 200
    assert [m['subject'] for m in response.json()['data']['messages']] == ['ours']
    with db.cursor() as cur:
        cur.execute('SELECT count(*) FROM agent_messages WHERE read')
        assert cur.fetchone()[0] == 0


@pytest.mark.django_db(transaction=True)
def test_a_sent_message_names_the_signed_in_sender(bus):  # noqa: F811
    client = _client('admin')
    response = _run(client, 'send_agent_message', {'from': 'someone-else', 'to': 'alice', 'subject': 'hello'})
    assert response.json()['data']['success'], response.content
    with db.cursor() as cur:
        cur.execute('SELECT from_agent FROM agent_messages')
        assert cur.fetchall() == [(client.handler._force_user.email,)]
