"""project~reassign: each Action moved through the save door, hooks and audit Log (the lead, 2026-11-29)."""
from unittest import mock

import pytest
from rest_framework.test import APIClient

from apps.core.models import Action, Contact
from apps.core.models.log import Log

pytestmark = pytest.mark.django_db


def test_reassign_moves_each_action_through_the_door_with_hooks_and_the_log():
    from apps.core.services.behaviours import behaviour_for
    from apps.transactions.models.project import Project
    project = Project.objects.create(name='Target', security_level=1)
    actions = [Action.objects.create(action={'en': f'a{i}'}, security_level=1) for i in range(2)]
    client = APIClient()
    client.force_authenticate(user=Contact.objects.create(email='pr-admin@example.com', role='admin'))
    cls = type(behaviour_for('project'))
    with mock.patch.object(cls, 'before_reassign', create=True) as before, \
         mock.patch.object(cls, 'after_reassign', create=True) as after:
        response = client.post(f'/wcapi/project/{project.pk}/reassign/', {'action_ids': [a.pk for a in actions]},
                               format='json')
    assert response.status_code == 200, response.content
    assert before.call_count == 1 and after.call_count == 1
    for a in actions:
        a.refresh_from_db()
        assert (a.project_id, a.project_name) == (project.pk, 'Target')
        assert Log.objects.filter(purpose='audit', model_name__iexact='action', record_id=a.pk).exists()


def test_a_role_that_edits_actions_but_not_their_project_is_refused_not_dropped():
    from apps.transactions.models.project import Project
    from tests.test_order_commands import _grant
    _grant('action', 'support', {'view': ['id', 'status'], 'edit': ['status'], 'scope': {}})
    _grant('project', 'support', {'view': ['id', 'name'], 'edit': [], 'scope': {}})
    project = Project.objects.create(name='Target', security_level=1)
    a = Action.objects.create(action={'en': 'a'}, security_level=1)
    client = APIClient()
    client.force_authenticate(user=Contact.objects.create(email='pr-support@example.com', role='support'))
    response = client.post(f'/wcapi/project/{project.pk}/reassign/', {'action_ids': [a.pk]}, format='json')
    assert response.status_code == 403 and 'field_not_editable' in str(response.content)
    a.refresh_from_db()
    assert a.project_id != project.pk
