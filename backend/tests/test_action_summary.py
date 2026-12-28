"""The next action, shown from refs without loading the Action (Bill, 2026-11-27: "{id, action[1],
assigned_to[1], dt_deadline}" and "Add status". The action should not load unless it is being changed in a dialog. It
is for display only in the .refs."). Entry [0] is the next action: open first, by deadline.
"""
import secrets

import pytest
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.core.models import Action, Contact
from apps.core.services import action_summary
from apps.orgs.models import OrgBase

pytestmark = pytest.mark.django_db

ANN = {'id': 9, 'attention': 'Ann Lee', 'role': 'sales', 'email': 'ann@example.com', 'org_id': 0}
BOB = {'id': 10, 'attention': 'Bob Ray', 'role': 'sales', 'email': 'bob@example.com', 'org_id': 0}


def _client():
    staff = (Contact.objects.filter(email='staff-as@example.com').first()
             or Contact.objects.create_superuser(email='staff-as@example.com', password=secrets.token_urlsafe(16)))
    client = APIClient()
    client.force_authenticate(staff)
    return client


def _put(client, model, pk, body):
    r = client.put(f'/wcapi/{model}/{pk}/', body, format='json', HTTP_HOST='localhost')
    assert r.status_code == 200, r.json()


def _listed(obj):
    obj.refresh_from_db()
    return ((obj.refs or {}).get('links') or {}).get('action') or []


def _org():
    return OrgBase.objects.create(org_type='customer', company='Summary Co')


# ── the builder ──

def test_an_entry_is_the_first_text_the_first_assignee_and_the_deadline():
    assert action_summary.entry({'id': 1, 'action': {'en': 'Call', 'es': 'Llamar'},
                                 'assigned_to': [ANN, BOB], 'dt_deadline': 1_795_000_000_000, 'status': 'open'}) == \
        {'id': 1, 'action': 'Call', 'assigned_to': 'Ann Lee', 'dt_deadline': 1_795_000_000_000, 'status': 'open'}
    assert action_summary.entry({'id': 2, 'action': {'es': 'Llamar'}, 'assigned_to': None, 'dt_deadline': None}) == \
        {'id': 2, 'action': 'Llamar', 'assigned_to': '', 'dt_deadline': 0, 'status': ''}
    assert action_summary.entry({'id': 3, 'action': {}, 'assigned_to': [], 'dt_deadline': 0}) == \
        {'id': 3, 'action': '', 'assigned_to': '', 'dt_deadline': 0, 'status': ''}


def test_the_next_action_is_first_open_by_deadline_none_last_then_closed():
    late = Action.objects.create(action={'en': 'late'}, status='open', dt_deadline=2_000)
    none = Action.objects.create(action={'en': 'none'}, status='open')
    soon = Action.objects.create(action={'en': 'soon'}, status='active', dt_deadline=1_000)
    done = Action.objects.create(action={'en': 'done'}, status='complete', dt_deadline=500)
    dropped = Action.objects.create(action={'en': 'dropped'}, status='canceled')
    order = [e['action'] for e in action_summary.entries([dropped.id, done.id, none.id, late.id, soon.id])]
    assert order == ['soon', 'late', 'none', 'done', 'dropped']


def test_a_link_to_a_missing_action_is_kept_last_not_dropped():
    call = Action.objects.create(action={'en': 'call'})
    assert action_summary.entries([999_999, call.id]) == [
        {'id': call.id, 'action': 'call', 'assigned_to': '', 'dt_deadline': 0, 'status': ''}, {'id': 999_999}]


# ── written when the link is made ──

def test_a_record_linking_an_action_saves_its_summary():
    client, org = _client(), _org()
    call = Action.objects.create(action={'en': 'Call back'}, assigned_to=[ANN], dt_deadline=1_795_000_000_000)
    _put(client, 'customer', org.id, {'refs.links.action': [{'id': call.id}]})
    assert _listed(org) == [{'id': call.id, 'action': 'Call back', 'assigned_to': 'Ann Lee',
                             'dt_deadline': 1_795_000_000_000, 'status': ''}]


def test_an_action_naming_a_record_writes_its_summary_there():
    client, org = _client(), _org()
    call = Action.objects.create(action={'en': 'Visit'}, assigned_to=[BOB])
    _put(client, 'action', call.id, {'refs.links.customer': [{'id': org.id}]})
    assert _listed(org) == [{'id': call.id, 'action': 'Visit', 'assigned_to': 'Bob Ray', 'dt_deadline': 0, 'status': ''}]


# ── refreshed when the action changes what it shows ──

def test_saving_the_action_refreshes_every_record_it_links_and_reorders():
    client, org, other = _client(), _org(), _org()
    first = Action.objects.create(action={'en': 'first'}, status='open', dt_deadline=1_000)
    second = Action.objects.create(action={'en': 'second'}, status='open', dt_deadline=2_000)
    _put(client, 'customer', org.id, {'refs.links.action': [{'id': first.id}, {'id': second.id}]})
    _put(client, 'action', first.id, {'refs.links.customer': [{'id': org.id}, {'id': other.id}]})
    assert [e['id'] for e in _listed(org)] == [first.id, second.id]

    version = OrgBase.objects.get(pk=org.pk).version
    first.refresh_from_db()
    _put(client, 'action', first.id, {'version': first.version, 'action': {'en': 'first, renamed'},
                                      'assigned_to': [BOB], 'status': 'complete'})
    assert [e['id'] for e in _listed(org)] == [second.id, first.id]      # closed goes after the open one
    assert _listed(org)[1] == {'id': first.id, 'action': 'first, renamed', 'assigned_to': 'Bob Ray', 'dt_deadline': 1_000, 'status': 'complete'}
    assert _listed(other) == [{'id': first.id, 'action': 'first, renamed', 'assigned_to': 'Bob Ray', 'dt_deadline': 1_000, 'status': 'complete'}]
    assert OrgBase.objects.get(pk=org.pk).version > version              # a form holding it reloads first


def test_an_action_save_that_changes_nothing_shown_writes_nothing_on_its_records():
    client, org = _client(), _org()
    call = Action.objects.create(action={'en': 'call'})
    _put(client, 'customer', org.id, {'refs.links.action': [{'id': call.id}]})
    version = OrgBase.objects.get(pk=org.pk).version
    call.refresh_from_db()
    _put(client, 'action', call.id, {'version': call.version, 'priority': 3})
    assert OrgBase.objects.get(pk=org.pk).version == version


# ── link removal ──

def test_removing_a_link_takes_the_summary_off_and_keeps_the_rest():
    client, org = _client(), _org()
    a = Action.objects.create(action={'en': 'a'}, dt_deadline=1_000)
    b = Action.objects.create(action={'en': 'b'}, dt_deadline=2_000)
    _put(client, 'customer', org.id, {'refs.links.action': [{'id': a.id}, {'id': b.id}]})
    org.refresh_from_db()
    _put(client, 'customer', org.id, {'version': org.version, 'refs.links.action': [{'id': b.id}]})
    assert _listed(org) == [{'id': b.id, 'action': 'b', 'assigned_to': '', 'dt_deadline': 2_000, 'status': ''}]

    r = client.delete(f'/wcapi/action/{b.id}/', HTTP_HOST='localhost')
    assert r.status_code in (200, 204), r.content
    assert _listed(org) == []


# ── the backfill ──

def test_the_backfill_lists_by_default_and_writes_with_apply(capsys, backup_file):
    org = _org()
    call = Action.objects.create(action={'en': 'old link'}, assigned_to=[ANN])
    OrgBase.objects.filter(pk=org.pk).update(refs={'links': {'action': [{'id': call.id}]}})

    call_command('fill_action_links')
    assert '1 to fill' in capsys.readouterr().out
    assert _listed(org) == [{'id': call.id}]                             # a dry run writes nothing

    call_command('fill_action_links', '--apply', '--backup', backup_file)
    assert '1 of 1 filled' in capsys.readouterr().out
    assert _listed(org) == [{'id': call.id, 'action': 'old link', 'assigned_to': 'Ann Lee', 'dt_deadline': 0, 'status': ''}]
    call_command('fill_action_links')
    assert '0 to fill' in capsys.readouterr().out


# ── a list shows it without loading the Action ──

def test_a_list_carries_the_summaries_in_refs():
    client, org = _client(), _org()
    call = Action.objects.create(action={'en': 'Call back'}, assigned_to=[ANN], dt_deadline=1_000, status='open')
    _put(client, 'customer', org.id, {'refs.links.action': [{'id': call.id}]})
    r = client.get('/wcapi/customer/', {'limit': 200}, HTTP_HOST='localhost')
    assert r.status_code == 200, r.content[:200]
    body = r.json()
    rows = (body.get('data') or body).get('results') or []
    row = next(x for x in rows if x['id'] == org.id)
    assert row['refs']['links']['action'] == [{'id': call.id, 'action': 'Call back', 'assigned_to': 'Ann Lee',
                                               'dt_deadline': 1_000, 'status': 'open'}]
