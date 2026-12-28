"""An admin tool runs for the role its Report names and for a superuser (Q731: "admin and
superusers"); one that names no role is refused to everyone (Q565). Only a superuser says what is a tool and
whose it is."""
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
    Report.objects.filter(config__command=(fields.get('config') or {}).get('command', COMMAND)).delete()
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


ADMINS = ('audit_field_behaviors', 'audit_select_lists')
SUPERUSERS = ('seed_model_definitions', 'seed_company_settings', 'load_demo_data', 'remove_demo_data', 'seed_demo')


@pytest.mark.parametrize('bundle', ['init-bundle.json', 'demo-bundle.json'])
def test_every_shipped_tool_names_a_role_and_the_ones_that_write_are_the_superusers(bundle):
    held = json.loads((BUNDLE.parent / bundle).read_text())
    tools = [r for r in held.get('reports') or held['data']['core.Report']
             if r.get('target_model') == 'setting' and r.get('category') == 'utility']
    assert {t['config']['command']: t['role_required'] for t in tools} == {
        **{c: 'admin' for c in ADMINS}, **{c: 'superuser' for c in SUPERUSERS}}
    assert {t['config']['command'] for t in tools} <= manage_view._ADMIN_TOOL_COMMANDS


@pytest.mark.parametrize('command', sorted(manage_view._SUPERUSER_COMMANDS))
def test_a_tool_that_writes_settings_is_a_superusers_whatever_role_its_report_names(the_command_itself_is_not_run, command):
    _tool('admin', config={'command': command})
    refused = _run('admin', command=command)
    assert refused.status_code == 403 and refused.json()['error']['code'] == 'role_required'
    assert the_command_itself_is_not_run == []
    assert _run('admin', superuser=True, command=command).status_code == 200


def test_no_request_packs_a_bundle_at_a_path_it_names(the_command_itself_is_not_run):
    """L9c-036: whoever signs in, and whatever Report names it, the bundle is packed in a shell."""
    _tool('superuser', config={'command': 'pack_demo_bundle'})
    answer = _run('superuser', superuser=True, command='pack_demo_bundle')
    assert answer.status_code == 400 and 'not in the admin tool allowlist' in answer.content.decode()
    assert the_command_itself_is_not_run == []


# ── who changes what makes a Report a tool ────────────────────────────────

def _login(role='admin', superuser=False):
    who = Contact.objects.create(email=f'{role}-{uuid.uuid4().hex[:8]}@example.com', role=role, is_superuser=superuser)
    return sign_in(APIClient(), who)


@pytest.mark.parametrize('sent', [
    {'role_required': 'admin'}, {'config': {'command': 'seed_freshstart'}}, {'config.command': 'pack_demo_bundle'},
    {'role_required': 'admin', 'config': {'command': 'seed_freshstart'}, 'config.command': 'seed_freshstart'}])
def test_an_admin_does_not_change_a_tools_role_or_command(sent):
    tool = _tool('superuser')
    r = _login().put(f'/wcapi/report/{tool.pk}/', {'version': tool.version, 'sort_order': 7, **sent}, format='json')
    assert r.status_code == 200, r.content
    tool.refresh_from_db()
    assert (tool.role_required, tool.config['command'], tool.sort_order) == ('superuser', COMMAND, 7)
    assert 'Not saved' in r.content.decode() and 'a superuser can' in r.content.decode()


def test_an_admin_edits_the_rest_of_a_tool_and_is_told_nothing_was_refused():
    tool = _tool('superuser')
    r = _login().put(f'/wcapi/report/{tool.pk}/', {'version': tool.version, 'role_required': 'superuser', 'explanation': 'zz',
                                                 'config': dict(tool.config)}, format='json')
    assert r.status_code == 200 and 'Not saved' not in r.content.decode(), r.content
    tool.refresh_from_db()
    assert (tool.explanation, tool.role_required, tool.config['command']) == ('zz', 'superuser', COMMAND)


def test_an_admins_copy_of_a_tool_is_not_theirs_to_open():
    tool = _tool('superuser')
    client = _login()
    client.post(f'/wcapi/report/{tool.pk}/clone/', {}, format='json')
    for copy in Report.objects.filter(target_model='setting', category='utility').exclude(pk=tool.pk):
        client.put(f'/wcapi/report/{copy.pk}/', {'version': copy.version, 'role_required': 'admin'}, format='json')
    assert not Report.objects.filter(config__command=COMMAND, role_required='admin').exists()


def test_an_admin_makes_no_tool_of_a_report_of_their_own():
    own = Report.objects.create(ida='own', name='Own', target_model='setting', category='utility', role_required='sales')
    client = _login()
    r = client.put(f'/wcapi/report/{own.pk}/', {'version': own.version, 'role_required': 'admin',
                                              'config': {'command': 'seed_freshstart'}}, format='json')
    assert r.status_code == 200, r.content
    own.refresh_from_db()
    assert own.role_required == 'admin'                 # an ordinary report's role is an admin's to set
    assert not own.config.get('command')
    assert client.post('/wcapi/_manage/', {'action': 'run_admin_tool', 'params': {'command': 'seed_freshstart', 'args': []}},
                       format='json').status_code == 403


def test_a_superuser_assigns_a_tool():
    tool = _tool('superuser')
    r = _login(superuser=True).put(f'/wcapi/report/{tool.pk}/', {
        'version': tool.version, 'role_required': 'admin', 'config': {'command': 'audit_field_behaviors'}}, format='json')
    assert r.status_code == 200, r.content
    tool.refresh_from_db()
    assert (tool.role_required, tool.config['command']) == ('admin', 'audit_field_behaviors')


def test_the_migration_moves_the_tools_that_still_say_admin(capsys):
    import importlib
    from django.apps import apps as registry
    Report.objects.filter(config__has_key='command').delete()
    made = {c: Report.objects.create(ida=f't-{c}', name=c, target_model='setting', category='utility',
                                     role_required=role, config={'command': c})
            for c, role in (('seed_demo', 'admin'), ('load_demo_data', 'sales'), ('audit_select_lists', 'admin'))}
    forward = importlib.import_module('apps.core.migrations.0118_tools_that_write_settings_or_sample_data').forward
    forward(registry, None)
    forward(registry, None)
    assert {c: Report.objects.get(pk=r.pk).role_required for c, r in made.items()} == {
        'seed_demo': 'superuser', 'load_demo_data': 'sales', 'audit_select_lists': 'admin'}
    assert capsys.readouterr().out.count('core.0118') == 1
