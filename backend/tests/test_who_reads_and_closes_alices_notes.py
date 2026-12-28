"""Alice's log and to-dos beside the door answer as the door does: the rows and leaves a role reads, and the
to-dos it may change (L7b-034, L7b-033)."""
import pytest
from django.utils.crypto import get_random_string
from rest_framework.test import APIClient

from apps.ai_assistant.services.notes import create_note
from apps.core.models import Action, Contact, Log

pytestmark = pytest.mark.django_db


def _as(role, **more):
    who = Contact.objects.create_user(email=f'{role}-{get_random_string(6).lower()}@example.fake',
                                      password=get_random_string(20), username='', role=role, **more)
    client = APIClient()
    client.force_authenticate(who)
    return client, who


@pytest.fixture
def notes():
    log = create_note('log', role='search', name='acme overdue', details={'query': 'acme overdue', 'user_id': 7})
    todo = create_note('pending', role='action_required', name='Call Acme', details={'balance': 900})
    return log, todo


@pytest.mark.parametrize('role', ['customer', 'buyer', 'vendor', 'manufacturer'])
def test_a_portal_login_reads_and_closes_nothing(notes, role):
    from apps.orgs.models import OrgBase
    org = OrgBase.objects.create(company='Acme', org_type='customer', security_level=1)
    client, who = _as(role, customer_id=org.pk, security_level=1)
    # Even a to-do linked to them: its text and details are the company's.
    Action.objects.filter(pk=notes[1].pk).update(security_level=1, refs={'links': {'customer': [{'id': org.pk}],
                                                                                   role: [{'id': org.pk}]}})
    for query in ('', '?category=log', '?category=pending'):
        reply = client.get(f'/wcapi/ai/report/{query}')
        assert reply.status_code == 403, reply.content
        assert b'acme overdue' not in reply.content and b'Call Acme' not in reply.content
    assert client.patch('/wcapi/ai/note/', {'id': notes[1].pk}, format='json').status_code in (403, 404)
    assert Action.objects.get(pk=notes[1].pk).status == 'open'


def test_an_admin_reads_both_and_closes_one_as_themselves(notes):
    client, who = _as('admin')
    data = client.get('/wcapi/ai/report/').json()['data']
    assert {i['category'] for i in data['items']} == {'log', 'pending'} and data['not_shown'] == []
    assert any(i['data'] == {'query': 'acme overdue', 'user_id': 7} for i in data['items'])
    reply = client.patch('/wcapi/ai/note/', {'id': notes[1].pk}, format='json')
    assert reply.status_code == 200, reply.content
    todo = Action.objects.get(pk=notes[1].pk)
    assert todo.status == 'complete' and todo.kanban_column == 'Complete' and todo.dt_completed


def test_the_rows_are_those_the_records_own_list_shows(notes):
    """A log above the reader's level is on neither."""
    client, who = _as('sales')
    Log.objects.filter(pk=notes[0].pk).update(security_level=99)
    listed = {r['id'] for r in client.get('/wcapi/log/').json()['data']['results']}
    shown = {i['id'] for i in client.get('/wcapi/ai/report/?category=log').json()['data']['items']}
    assert notes[0].pk not in shown and shown <= listed


def test_only_an_alice_to_do_is_closed_here():
    client, who = _as('admin')
    other = Action.objects.create(purpose='task', status='open', action={'en': 'Mine'})
    assert client.patch('/wcapi/ai/note/', {'id': other.pk}, format='json').status_code == 404
    assert client.patch('/wcapi/ai/note/', {'id': 'x'}, format='json').status_code == 400
