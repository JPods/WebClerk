"""`_manage` money and journal actions go by role (security audit H1 step one, Bill 2026-11-29).

Bill's rule: "accounts read everyone, edit only accounting, admin+", and "everyone" there means
the employees. Before this, any staff role reached every one of them, an outside rep included:
on a copy of wc_demo a rep login that the door showed no journals read every customer's
receivables through `get_collections_dashboard`. Outside money and journals nothing changes:
people must be able to do their job.
"""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.views import manage_view

pytestmark = pytest.mark.django_db

WRITE = sorted(manage_view.ACCOUNTS_WRITE_ACTIONS)
READ = sorted(manage_view.ACCOUNTS_READ_ACTIONS)


def _client(role, **extra):
    user = Contact.objects.create(email=f'{role}-{Contact.objects.count()}@example.com', role=role, **extra)
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _post(client, action, params=None):
    return client.post('/wcapi/_manage/', {'action': action, 'params': params or {}}, format='json')


def _refused_by_role(response):
    return response.status_code == 403 and 'role_required' in str(response.content)


def test_every_listed_action_is_a_real_action():
    missing = (manage_view.ACCOUNTS_WRITE_ACTIONS | manage_view.ACCOUNTS_READ_ACTIONS
               | manage_view.EMPLOYEE_DECISION_ACTIONS) - set(manage_view._ACTION_DISPATCH)
    assert not missing


def test_a_rep_cannot_read_receivables():
    response = _post(_client('rep'), 'get_collections_dashboard')
    assert _refused_by_role(response), response.content


@pytest.mark.parametrize('role', ['rep', 'agent'])
@pytest.mark.parametrize('action', READ + WRITE)
def test_rep_and_agent_reach_no_money_action(role, action):
    assert _refused_by_role(_post(_client(role, is_staff=True), action))


@pytest.mark.parametrize('role', ['sales', 'production', 'warehouse', 'support'])
@pytest.mark.parametrize('action', WRITE)
def test_an_employee_outside_accounting_cannot_move_money(role, action):
    response = _post(_client(role, is_staff=True), action)
    assert _refused_by_role(response), (action, response.content)
    # The refusal says who may.
    assert 'accounting' in response.json()['message'] and 'admin' in response.json()['message']


@pytest.mark.parametrize('role', ['admin', 'accounting', 'sales', 'production', 'warehouse', 'support'])
@pytest.mark.parametrize('action', READ)
def test_every_employee_reads_accounts(role, action):
    assert not _refused_by_role(_post(_client(role, is_staff=True), action))


@pytest.mark.parametrize('role', ['admin', 'accounting'])
@pytest.mark.parametrize('action', WRITE)
def test_admin_and_accounting_pass_the_role_gate(role, action):
    assert not _refused_by_role(_post(_client(role, is_staff=True), action))


def test_a_superuser_passes():
    client = _client('user', is_superuser=True, is_staff=True)
    assert not _refused_by_role(_post(client, 'apply_cash_to_invoice'))


def test_act_as_does_not_lend_an_agent_the_money_role():
    """The table reads the login's own role: an agent acting as accounting is still an agent."""
    client = _client('agent', is_staff=True)
    response = client.post('/wcapi/_manage/', {'action': 'get_collections_dashboard', 'params': {}},
                           format='json', HTTP_X_WC_ACT_AS='accounting')
    assert _refused_by_role(response)


@pytest.mark.parametrize('action', ['get_report_registry', 'get_sales_dashboard', 'get_open_backorders'])
def test_actions_outside_money_stay_open_to_a_rep(action):
    assert not _refused_by_role(_post(_client('rep'), action))


@pytest.mark.parametrize('role', ['sales', 'production', 'warehouse', 'support', 'accounting', 'admin'])
def test_every_employee_may_override_a_credit_limit(role):
    """Bill, 2026-11-29: a credit override "is an internal company issue" — the company's
    employees decide, not the software."""
    assert not _refused_by_role(_post(_client(role, is_staff=True), 'acknowledge_credit_override'))


@pytest.mark.parametrize('role', ['rep', 'agent'])
def test_rep_and_agent_do_not_override_a_credit_limit(role):
    assert _refused_by_role(_post(_client(role, is_staff=True), 'acknowledge_credit_override'))
