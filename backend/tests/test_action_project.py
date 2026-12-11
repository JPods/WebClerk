"""An action's project is chosen, and its name follows (Bill, 2026-12-11)."""
import uuid

import pytest
from rest_framework.test import APIClient

from apps.core.models import Action, Contact
from apps.transactions.models import Project

pytestmark = pytest.mark.django_db


def _client():
    admin = Contact.objects.create(email=f'admin-{uuid.uuid4().hex[:8]}@example.com', role='admin')
    client = APIClient()
    client.force_authenticate(user=admin)
    return client


def _action(client):
    made = client.post('/wcapi/action/', {}, format='json')
    assert made.status_code == 200, made.content
    return made.json()['data']['id']


def _save(client, action_id, body):
    return client.put(f'/wcapi/action/{action_id}/', body, format='json')


def test_choosing_a_project_copies_its_name_and_ida():
    client = _client()
    project = Project.objects.create(name='Sintered Solutions')
    action_id = _action(client)
    assert _save(client, action_id, {'project_id': project.pk}).status_code == 200
    action = Action.objects.get(pk=action_id)
    assert (action.project_id, action.project_name, action.project_ida) == (project.pk, 'Sintered Solutions', project.ida)


def test_a_name_that_is_one_projects_takes_that_project():
    client = _client()
    project = Project.objects.create(name='Sintered Solutions')
    action_id = _action(client)
    assert _save(client, action_id, {'project_name': 'sintered solutions'}).status_code == 200
    action = Action.objects.get(pk=action_id)
    assert (action.project_id, action.project_name) == (project.pk, 'Sintered Solutions')


def test_a_name_that_is_no_projects_is_kept_without_a_project():
    client = _client()
    project = Project.objects.create(name='Sintered Solutions')
    action_id = _action(client)
    _save(client, action_id, {'project_id': project.pk})
    assert _save(client, action_id, {'project_name': 'Backorders'}).status_code == 200
    action = Action.objects.get(pk=action_id)
    assert (action.project_id, action.project_name, action.project_ida) == (0, 'Backorders', '')


def test_clearing_the_project_clears_its_name():
    client = _client()
    project = Project.objects.create(name='Sintered Solutions')
    action_id = _action(client)
    _save(client, action_id, {'project_id': project.pk})
    assert _save(client, action_id, {'project_id': 0}).status_code == 200
    action = Action.objects.get(pk=action_id)
    assert (action.project_id, action.project_name) == (0, '')


def test_a_project_that_does_not_exist_is_refused():
    client = _client()
    action_id = _action(client)
    refused = _save(client, action_id, {'project_id': 987654})
    assert refused.status_code == 400 and b'project_not_found' in refused.content


def test_a_deadline_fills_an_empty_expected_date_and_leaves_a_set_one():
    client = _client()
    action_id = _action(client)
    assert _save(client, action_id, {'dt_deadline': 1798091999999}).status_code == 200
    assert Action.objects.get(pk=action_id).dt_expected == 1798091999999
    assert _save(client, action_id, {'dt_deadline': 1798178399999}).status_code == 200
    assert Action.objects.get(pk=action_id).dt_expected == 1798091999999


def test_an_assigned_contact_is_one_of_the_actions_contacts():
    client = _client()
    person = Contact.objects.create(name_first='Mark', name_last='Twain')
    action_id = _action(client)
    saved = _save(client, action_id, {'assigned_to': [{'id': person.pk, 'attention': 'Mark Twain'}]})
    assert saved.status_code == 200, saved.content
    action = Action.objects.get(pk=action_id)
    assert person.pk in [e['id'] for e in action.refs['links']['contact']]
    on_contact = (Contact.objects.get(pk=person.pk).refs or {}).get('links', {}).get('action', [])
    assert action_id in [e.get('id') for e in on_contact]
