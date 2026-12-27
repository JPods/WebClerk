"""An admin tool runs for the role its Report names and for a superuser (Q731: "admin and
superusers"); one that names no role is refused to everyone (Q565)."""
import json
import uuid
from pathlib import Path

import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact, Report
from apps.core.views import manage_view
from tests.utils import sign_in

pytestmark = pytest.mark.django_db
COMMAND = 'audit_select_lists'
BUNDLE = Path(__file__).resolve().parent.parent / 'init-bundle.json'


@pytest.fixture(autouse=True)
def the_command_itself_is_not_run(monkeypatch):
    ran = []
    from django.core import management
    monkeypatch.setattr(management, 'call_command', lambda name, *a, **k: ran.append(name))
    return ran


def _tool(role, **fields):
    Report.objects.filter(config__command=COMMAND).delete()
    return Report.objects.create(ida='admin-tool-audit-select-lists', name='Audit Select Lists', target_model='setting',
                                 category='utility', role_required=role, **{'config': {'command': COMMAND}, **fields})


def _run(role, superuser=False, command=COMMAND):
    who = Contact.objects.create(email=f'{role}-{uuid.uuid4().hex[:8]}@example.com', role=role, is_superuser=superuser)
    return sign_in(APIClient(), who).post('/wcapi/_manage/', {'action': 'run_admin_tool',
                                                              'params': {'command': command, 'args': []}}, format='json')


@pytest.mark.parametrize('role, superuser, status', [
    ('admin', False, 200), ('admin', True, 200),
    ('accounting', False, 403), ('sales', False, 403), ('agent', False, 403), ('rep', False, 403)])
def test_a_tool_given_to_admin_runs_for_admin_and_superuser(the_command_itself_is_not_run, role, superuser, status):
    _tool('admin')
    r = _run(role, superuser)
    assert r.status_code == status, r.content
    assert the_command_itself_is_not_run == ([COMMAND] if status == 200 else [])


def test_a_tool_kept_for_superusers_is_refused_to_an_admin(the_command_itself_is_not_run):
    _tool('superuser')
    refused = _run('admin')
    assert refused.status_code == 403 and refused.json()['error']['code'] == 'role_required'
    assert _run('admin', superuser=True).status_code == 200


@pytest.mark.parametrize('role', ['', None, '*', 'all'])
@pytest.mark.parametrize('superuser', [False, True])
def test_a_tool_that_names_no_role_is_refused_to_everyone(the_command_itself_is_not_run, role, superuser):
    _tool(role)
    refused = _run('admin', superuser)
    assert refused.status_code == 403 and refused.json()['error']['code'] == 'tool_without_role'
    assert the_command_itself_is_not_run == []


def test_a_command_with_no_tool_or_one_switched_off_is_refused(the_command_itself_is_not_run):
    _tool('admin', is_active=False)
    assert _run('admin', superuser=True).status_code == 403
    assert the_command_itself_is_not_run == []


def test_every_shipped_tool_names_a_role():
    tools = [r for r in json.loads(BUNDLE.read_text())['reports']
             if r.get('target_model') == 'setting' and r.get('category') == 'utility']
    assert {t['config']['command']: t['role_required'] for t in tools} == {
        c: 'admin' for c in ('audit_field_behaviors', 'audit_select_lists', 'seed_model_definitions',
                             'seed_company_settings', 'load_demo_data', 'remove_demo_data', 'seed_demo')}
    assert {t['config']['command'] for t in tools} <= manage_view._ADMIN_TOOL_COMMANDS
