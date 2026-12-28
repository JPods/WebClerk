"""A person is assigned by attention, with ida and id (Bill, 2026-11-28).

An action's assigned_to is a roster of {id, ida, attention, org_id, email, role}. Any contact may
be on it, staff or not. The server fills ida and attention from the contact; a writer that still
sends the old ``name`` key is refused, not read as nobody.
"""
import secrets

import pytest
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.core.models import Action, Contact
from apps.core.services import action_summary
from apps.orgs.models import OrgBase

pytestmark = pytest.mark.django_db

KEYS = {'id', 'ida', 'attention', 'org_id', 'email', 'role'}


def _client():
    staff = (Contact.objects.filter(email='staff-roster@example.com').first()
             or Contact.objects.create_superuser(email='staff-roster@example.com', password=secrets.token_urlsafe(16)))
    client = APIClient()
    client.force_authenticate(staff)
    return client


def _outside():
    """A customer's contact: not staff, no login."""
    org = OrgBase.objects.create(org_type='customer', company='Jordan')
    person = Contact.objects.create(email='office@jordan.example', name_first='Rania', name_last='Haddad',
                                    attention='Ministry of Transport desk', role='customer', customer_id=org.pk)
    return org, person


def test_a_contact_who_is_not_staff_is_assigned_by_attention_with_ida_and_id():
    org, person = _outside()
    assert not person.is_staff
    action = Action.objects.create(action={'en': 'Map ROW'})

    r = _client().put(f'/wcapi/action/{action.pk}/', {'version': action.version, 'assigned_to': [{'id': person.pk}]},
                      format='json', HTTP_HOST='localhost')
    assert r.status_code == 200, r.json()

    action.refresh_from_db()
    person.refresh_from_db()
    assert action.assigned_to == [{'id': person.pk, 'ida': person.ida, 'attention': 'Ministry of Transport desk',
                                   'org_id': org.pk, 'email': 'office@jordan.example', 'role': 'customer'}]
    assert person.ida                                                    # the entry carries a real ida
    assert action.contact_id == person.pk                                # the first person is responsible


def test_attention_falls_back_to_first_and_last_name_when_the_contact_has_none():
    person = Contact.objects.create(email='nameonly@example.com', name_first='Omar', name_last='Saleh')
    Contact.objects.filter(pk=person.pk).update(attention='')
    action = Action.objects.create(action={'en': 'a'}, assigned_to=[{'id': person.pk}])
    assert action.assigned_to[0]['attention'] == 'Omar Saleh'


def test_a_person_given_by_attention_alone_resolves_only_when_one_contact_has_it():
    _org, person = _outside()
    one = Action.objects.create(action={'en': 'a'}, assigned_to=['ministry of transport desk'])
    assert one.assigned_to[0]['id'] == person.pk
    assert one.assigned_to[0]['attention'] == 'Ministry of Transport desk'

    Contact.objects.create(email='second@jordan.example', attention='Ministry of Transport desk')
    two = Action.objects.create(action={'en': 'b'}, assigned_to=[{'attention': 'Ministry of Transport desk'}])
    assert two.assigned_to == [{'id': None, 'ida': '', 'attention': 'Ministry of Transport desk',
                                'org_id': None, 'email': '', 'role': ''}]


def test_the_old_name_key_is_refused_by_the_door_and_says_what_is_taken():
    action = Action.objects.create(action={'en': 'a'})
    r = _client().put(f'/wcapi/action/{action.pk}/',
                      {'version': action.version, 'assigned_to': [{'id': 1, 'name': 'Ann Lee'}]},
                      format='json', HTTP_HOST='localhost')
    assert r.status_code == 400, r.json()
    assert 'does not take name' in str(r.json())
    action.refresh_from_db()
    assert action.assigned_to == []


def test_the_next_action_summary_says_the_person_by_attention():
    _org, person = _outside()
    assert action_summary.entry({'id': 1, 'action': {'en': 'Call'}, 'dt_deadline': 0, 'status': 'open',
                                 'assigned_to': [{'id': person.pk, 'attention': 'Ministry of Transport desk'}]}
                                )['assigned_to'] == 'Ministry of Transport desk'


def test_conform_roster_lists_by_default_and_rewrites_with_apply(capsys, backup_file):
    org, person = _outside()
    old = Action.objects.create(action={'en': 'old'})
    signoff = Action.objects.create(action={'en': 'signoff'})
    Action.objects.filter(pk=old.pk).update(assigned_to=[
        {'id': person.pk, 'name': 'Rania Haddad', 'email': 'office@jordan.example', 'org_id': org.pk, 'role': 'customer'},
        {'id': None, 'name': 'Nobody Known', 'email': '', 'org_id': None, 'role': ''}])
    Action.objects.filter(pk=signoff.pk).update(assigned_to=[{'contact_id': person.pk, 'name': 'Rania Haddad'}])

    call_command('conform_roster')
    out = capsys.readouterr().out
    assert '1 roster(s) to rewrite, 1 left alone' in out
    old.refresh_from_db()
    assert 'name' in old.assigned_to[0]                                  # a dry run writes nothing

    call_command('conform_roster', '--apply', '--backup', backup_file)
    assert '1 of 1 rewritten, 1 left alone' in capsys.readouterr().out
    old.refresh_from_db()
    signoff.refresh_from_db()
    assert [set(e) for e in old.assigned_to] == [KEYS, KEYS]
    assert old.assigned_to[0]['attention'] == 'Ministry of Transport desk'
    assert old.assigned_to[0]['ida'] == Contact.objects.get(pk=person.pk).ida
    assert old.assigned_to[1] == {'id': None, 'ida': '', 'attention': 'Nobody Known', 'org_id': None, 'email': '', 'role': ''}
    assert signoff.assigned_to == [{'contact_id': person.pk, 'name': 'Rania Haddad'}]

    call_command('conform_roster')
    assert '0 roster(s) to rewrite, 1 left alone' in capsys.readouterr().out


def test_conform_roster_gives_the_action_definition_the_new_roster_leaves():
    from apps.core.management.commands.conform_roster import conformed_access
    old = {'sets': {'all': ['assigned_to.email', 'assigned_to.id', 'assigned_to.name', 'status']},
           'roles': {'buyer': {'view': ['assigned_to.name', 'priority'], 'edit': ['priority']},
                     'admin': {'view': ['@all'], 'edit': ['@all']}}}
    new = conformed_access(old)
    assert new['sets']['all'] == ['assigned_to.email', 'assigned_to.id', 'assigned_to.ida', 'assigned_to.attention', 'status']
    assert new['roles']['buyer'] == {'view': ['assigned_to.attention', 'priority'], 'edit': ['priority']}
    assert new['roles']['admin'] == {'view': ['@all'], 'edit': ['@all']}
    assert conformed_access(new) == new                                  # a second pass changes nothing
    assert old['sets']['all'][2] == 'assigned_to.name'                   # the input is not changed


@pytest.mark.parametrize('bundle', ['init-bundle.json', 'settings-bundle.json', 'demo-bundle.json'])
def test_the_shipped_action_definition_lists_attention_and_ida_and_not_name(bundle):
    import json
    from pathlib import Path
    from django.conf import settings as dj
    shipped = json.loads((Path(dj.BASE_DIR) / bundle).read_text())
    action = next(s for s in shipped['settings'] if s.get('ida') == 'wc-model-action')
    for name, leaves in action['config']['access']['sets'].items():
        roster = {leaf for leaf in leaves if leaf.startswith('assigned_to.')}
        assert roster == {'assigned_to.attention', 'assigned_to.email', 'assigned_to.id', 'assigned_to.ida',
                          'assigned_to.org_id', 'assigned_to.role'}, name
