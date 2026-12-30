"""Bill, 2026-12-30: "Reps, vendors, manufacturers should only see Projects and actions where they are listed in
refs.links... These can display in Kanban and Gantt. We want to collaborate with outside contributors."

Listed (access.listed_in_links): the login's organization under the role's own key (refs.links.vendor holds vendor
organizations), or the person under refs.links.contact, where a project's people (Kanban's Project Contacts) and an
Action's assignee are written. A project is read only for them, by the definition's customer_view set: no budget,
profit, process or partner comments. One they are not listed on answers as one that does not exist.
"""
import importlib
import json
from pathlib import Path

import pytest

from apps.core.models import Action
from apps.core.services import access
from apps.orgs.models import OrgBase
from apps.transactions.models.project import Project
from tests.command_roles import login, shipped_access  # noqa: F401  (a fixture)

pytestmark = pytest.mark.django_db
BACKEND = Path(__file__).resolve().parent.parent
BUNDLES = {'backend/init-bundle.json': BACKEND / 'init-bundle.json',
           'backend/settings-bundle.json': BACKEND / 'settings-bundle.json',
           'backend/demo-bundle.json': BACKEND / 'demo-bundle.json',
           'settings-bundle.json': BACKEND.parent / 'settings-bundle.json'}
SEEN = {'security_level': 1}


def _collaborator(role):
    """A login of this role whose organization is of that kind, and another organization of the kind."""
    org = OrgBase.objects.create(company=f'{role} Co', org_type=role, is_active=True)
    other = OrgBase.objects.create(company=f'Another {role}', org_type=role, is_active=True)
    person, client = login(role, **{role: org})
    return person, client, org, other


def _rows(model, role, person, org, other):
    """Four rows: one that lists the organization, one that lists the person, one that lists another organization and
    another person, one that lists nobody."""
    stranger = login(role, **{role: other})[0]
    named = {'project': lambda n: {'name': n}, 'action': lambda n: {'action': {'en': n}, 'status': 'open'}}[model]
    cls = {'project': Project, 'action': Action}[model]
    return {
        'org': cls.objects.create(refs={'links': {role: [{'id': org.pk}]}}, **named('Lists the organization'), **SEEN),
        'person': cls.objects.create(refs={'links': {'contact': [{'id': person.pk, 'attention': 'On it'}]}},
                                     **named('Lists the person'), **SEEN),
        'others': cls.objects.create(refs={'links': {role: [{'id': other.pk}], 'contact': [{'id': stranger.pk}]}},
                                     **named('Lists someone else'), **SEEN),
        'nobody': cls.objects.create(**named('Lists nobody'), **SEEN),
    }


def _listed(client, model):
    answer = client.get(f'/wcapi/{model}/', {'limit': 500})
    assert answer.status_code == 200, answer.content[:300]
    data = answer.json()['data']
    return {row['id'] for row in (data['results'] if isinstance(data, dict) else data)}


@pytest.mark.parametrize('model', access.COLLABORATED)
@pytest.mark.parametrize('role', access.COLLABORATORS)
def test_a_collaborator_sees_the_ones_that_list_them_and_no_other(role, model, shipped_access):  # noqa: F811
    person, client, org, other = _collaborator(role)
    rows = _rows(model, role, person, org, other)
    mine, not_mine = {rows['org'].pk, rows['person'].pk}, {rows['others'].pk, rows['nobody'].pk}
    assert _listed(client, model) & (mine | not_mine) == mine
    for pk in mine:
        assert client.get(f'/wcapi/{model}/{pk}/').status_code == 200
    no_such = client.get(f'/wcapi/{model}/999999999/')
    assert no_such.json()['data'].get('record') is None
    for pk in not_mine:                                 # word for word what an id nobody has answers
        gone = client.get(f'/wcapi/{model}/{pk}/')
        assert (gone.status_code, gone.content) == (no_such.status_code, no_such.content)


@pytest.mark.parametrize('role', access.COLLABORATORS)
def test_a_project_is_read_only_for_them_and_shows_no_budget_or_profit(role, shipped_access):  # noqa: F811
    person, client, org, other = _collaborator(role)
    project = Project.objects.create(name='Fit-out', status='open', refs={'links': {role: [{'id': org.pk}]}},
                                     logistics={'budget': 5000, 'notes': 'inside only'}, **SEEN)
    record = client.get(f'/wcapi/project/{project.pk}/').json()['data']
    record = record.get('record', record)
    assert record['name'] == 'Fit-out' and record['status'] == 'open'
    assert 'budget' not in (record.get('logistics') or {}) and 'notes' not in (record.get('logistics') or {})
    assert 'profit' not in record and 'profit_velocity' not in record
    changed = client.put(f'/wcapi/project/{project.pk}/', {'id': project.pk, 'name': 'Theirs now'}, format='json')
    project.refresh_from_db()
    assert project.name == 'Fit-out'
    if changed.status_code == 200:                      # the door's way with a field a role may not change: left, and said
        assert f'Not saved: name. The {role} role may not change it' in ' '.join(changed.json()['data']['messages'])
    else:
        assert changed.status_code in (400, 403), changed.content[:300]
    made = client.post('/wcapi/project/', {'name': 'A project of their own'}, format='json')
    assert made.status_code in (400, 403) and not Project.objects.filter(name='A project of their own').exists()
    assert client.delete(f'/wcapi/project/{project.pk}/').status_code in (400, 403, 405)
    assert Project.objects.filter(pk=project.pk).exists()


@pytest.mark.parametrize('model', access.COLLABORATED)
@pytest.mark.parametrize('role', ['sales', 'admin', 'production'])
def test_an_employee_sees_them_all_as_before(role, model, shipped_access):  # noqa: F811
    person, _client, org, other = _collaborator('vendor')
    rows = _rows(model, 'vendor', person, org, other)
    client = login(role)[1]
    every = {row.pk for row in rows.values()}
    assert _listed(client, model) & every == every
    assert all(client.get(f'/wcapi/{model}/{pk}/').status_code == 200 for pk in every)


def test_a_collaborator_with_no_organization_sees_only_what_lists_the_person(shipped_access):  # noqa: F811
    """An empty list of organizations matches nothing: it is not 'every row whose list is empty'."""
    person, client = login('vendor')
    theirs = Project.objects.create(name='Lists the person', refs={'links': {'contact': [{'id': person.pk}]}}, **SEEN)
    Project.objects.create(name='Lists no vendor', refs={'links': {'vendor': []}}, **SEEN)
    Project.objects.create(name='No links', **SEEN)
    assert _listed(client, 'project') == {theirs.pk}


# ── the shipped files and the stored definitions ──

def _access(path, model):
    return next(s['config']['access'] for s in json.loads(path.read_text())['settings']
                if s.get('purpose') == 'wc:model' and s.get('parent_model') == model)


@pytest.mark.parametrize('name', BUNDLES)
@pytest.mark.parametrize('model', access.COLLABORATED)
def test_every_shipped_block_of_a_collaborator_carries_the_rule(name, model):
    roles = _access(BUNDLES[name], model)['roles']
    held = {role: roles[role].get('scope') for role in access.COLLABORATORS if isinstance(roles.get(role), dict)}
    assert held == {role: access.listed_in_links(role) for role in held}
    if model == 'project':
        assert {role: roles.get(role) for role in access.COLLABORATORS} == {
            role: access.collaborator_project_block(role) for role in access.COLLABORATORS}


@pytest.mark.parametrize('name', BUNDLES)
def test_what_a_collaborator_reads_of_a_project_is_enough_for_kanban_and_gantt_and_no_figure(name):
    acc = _access(BUNDLES[name], 'project')
    reads = set(access.expand_sets(['@customer_view'], acc['sets']))
    assert {'id', 'ida', 'name', 'status', 'is_active', 'dt_start', 'dt_end', 'parent_id', 'category'} <= reads
    assert any(leaf.startswith('prefs.') for leaf in reads)
    inside = [leaf for leaf in reads if leaf.startswith(('logistics.budget', 'logistics.notes', 'profit', 'comments.process',
                                                         'comments.partner', 'refs.links'))]
    assert not inside, inside


def test_the_migration_gives_a_stored_definition_the_rule_and_leaves_a_companys_own_scope():
    rule = importlib.import_module('apps.core.migrations.0133_collaborators_see_the_projects_and_actions_that_list_them')
    for role in access.COLLABORATORS:                       # the frozen copy is the rule
        assert rule.listed(role) == access.listed_in_links(role)
        assert rule.project_block(role) == access.collaborator_project_block(role)
    block = {'view': ['id'], 'edit': [], 'create': False, 'delete': False}
    own = {'vendor_id__in': '$user.org_ids.vendor'}
    action = {'access': {'sets': {}, 'roles': {
        'rep': {**block, 'scope': {'refs__links__rep__contains': [{'id': '$user.contact_id'}]}},
        'vendor': {**block, 'scope': {'refs__links__vendor__contains': [{'id': '$user.org_ids.vendor'}]}},
        'manufacturer': {**block, 'scope': own}, 'sales': dict(block)}}}
    ruled, left = rule.as_ruled('action', action)
    roles = ruled['access']['roles']
    assert roles['rep'] == {**block, 'scope': access.listed_in_links('rep')}
    assert roles['vendor'] == {**block, 'scope': access.listed_in_links('vendor')}
    assert roles['manufacturer'] == {**block, 'scope': own} and left == ['manufacturer']
    assert roles['sales'] == block
    assert rule.as_ruled('action', ruled) == (ruled, ['manufacturer'])          # again changes nothing
    wrong = {'access': {'sets': {}, 'roles': {'vendor': {**block, 'scope': access.listed_in_links('vendor'),
                                                         'edit_scope': {'assigned_to_id': '$user.contact_id'}}}}}
    assert rule.as_ruled('action', wrong)[0]['access']['roles']['vendor']['edit_scope'] == access.VENDOR_CHANGES_ACTIONS

    project = {'access': {'sets': {'customer_view': ['id', 'name']}, 'roles': {'vendor': dict(block), 'sales': dict(block)}}}
    ruled, left = rule.as_ruled('project', project)
    roles = ruled['access']['roles']
    assert roles['vendor'] == {**block, 'scope': access.listed_in_links('vendor')} and left == []
    assert roles['rep'] == access.collaborator_project_block('rep')
    assert roles['manufacturer'] == access.collaborator_project_block('manufacturer')
    bare = {'access': {'sets': {}, 'roles': {'sales': dict(block)}}}               # no set to read by: no block is made
    assert rule.as_ruled('project', bare) == (bare, [])
    assert rule.as_ruled('action', bare) == (bare, [])                             # an Action block is not invented


def test_the_migration_runs_on_the_stored_definitions(shipped_access):  # noqa: F811
    from django.apps import apps as django_apps
    from apps.core.models import Setting
    rule = importlib.import_module('apps.core.migrations.0133_collaborators_see_the_projects_and_actions_that_list_them')
    stored = Setting.objects.get(purpose='wc:model', parent_model='action')
    config = json.loads(json.dumps(stored.config))
    config['access']['roles']['rep']['scope'] = {'refs__links__rep__contains': [{'id': '$user.contact_id'}]}
    Setting.objects.filter(pk=stored.pk).update(config=config)
    rule.forward(django_apps, None)
    stored.refresh_from_db()
    assert stored.config['access']['roles']['rep']['scope'] == access.listed_in_links('rep')


def test_a_vendor_changes_the_status_of_an_action_assigned_to_them_and_of_no_other(shipped_access):  # noqa: F811
    """The shipped edit scope named assigned_to_id, a field an Action does not have: opening one by id was a server
    error. It is the Actions whose assigned_to lists them (access.VENDOR_CHANGES_ACTIONS)."""
    assert shipped_access['action']['roles']['vendor']['edit_scope'] == access.VENDOR_CHANGES_ACTIONS
    person, client, org, other = _collaborator('vendor')
    links = {'links': {'vendor': [{'id': org.pk}]}}
    theirs = Action.objects.create(action={'en': 'Quote the steel'}, status='open', refs=links,
                                   assigned_to=[{'id': person.pk}], **SEEN)
    seen_only = Action.objects.create(action={'en': 'Review the drawings'}, status='open', refs=links, **SEEN)
    for action in (theirs, seen_only):
        assert client.get(f'/wcapi/action/{action.pk}/').status_code == 200
        client.put(f'/wcapi/action/{action.pk}/', {'id': action.pk, 'status': 'in-progress'}, format='json')
        action.refresh_from_db()
    assert (theirs.status, seen_only.status) == ('in-progress', 'open')
