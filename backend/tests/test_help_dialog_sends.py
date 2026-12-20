"""Every employee may send from the Help dialog (Bill, 2026-12-18, Q315): a training note or
feedback (an ai_message), and a question to WCHQ. They do not read other people's messages."""
import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from apps.ai_assistant.models.message import AiMessage
from apps.core.models import Contact
from apps.core.services.access import EMPLOYEE_ROLES

pytestmark = pytest.mark.django_db

BELOW_ADMIN = [r for r in EMPLOYEE_ROLES if r not in ('superuser', 'admin')]
NOTE = {'kind': 'feedback', 'sender': 'user', 'receiver': 'alice', 'subject': 'Training Note: /db/order',
        'body': 'tn- the total jumped', 'context': {'page': '/db/order', 'training_note': True}}


def _client(role):
    user = Contact.objects.create(email=f'{role}-{Contact.objects.count()}@example.com', role=role)
    client = APIClient()
    client.force_authenticate(user=user)
    return client, user


def _send(client, **values):
    """As the browser's createRecord: new, then its values."""
    made = client.post('/wcapi/ai_message/', {}, format='json')
    if made.status_code >= 300:
        return made, None
    pk = made.json()['data']['id']
    return client.put(f'/wcapi/ai_message/{pk}/', {**NOTE, **values, 'id': pk}, format='json'), pk


@pytest.mark.parametrize('role', BELOW_ADMIN)
def test_an_employee_sends_a_note_and_reads_only_their_own(role):
    client, user = _client(role)
    other = AiMessage.objects.create(kind='feedback', sender='user', receiver='alice', body='private', security_level=1)
    response, pk = _send(client)
    assert response.status_code == 200, response.content
    sent = AiMessage.objects.get(pk=pk)
    assert (sent.body, sent.sender_contact_id, sent.context['training_note']) == (NOTE['body'], user.pk, True)
    assert client.get(f'/wcapi/ai_message/{pk}/').json()['data']['record']['body'] == NOTE['body']
    assert client.get(f'/wcapi/ai_message/{other.pk}/').json()['data']['record'] is None
    assert [r['id'] for r in client.get('/wcapi/ai_message/').json()['data']['results']] == [pk]
    assert client.put(f'/wcapi/ai_message/{other.pk}/', {'id': other.pk, 'body': 'x'}, format='json').status_code >= 400
    assert client.delete(f'/wcapi/ai_message/{pk}/').status_code >= 400


def test_the_sender_is_the_login_and_clearance_is_not_theirs_to_set():
    client, user = _client('sales')
    _send(client, sender_contact_id=999, clearance='cleared', classification='technical')
    sent = AiMessage.objects.get(body=NOTE['body'])
    assert sent.sender_contact_id == user.pk and sent.clearance == 'local'


def test_an_employee_does_not_send_a_directive_to_an_agent():
    client, _user = _client('sales')
    response, pk = _send(client, kind='directive')
    assert response.status_code == 403 and AiMessage.objects.get(pk=pk).kind != 'directive'


@pytest.mark.parametrize('role, ok', [(r, True) for r in EMPLOYEE_ROLES if r != 'superuser']
                         + [('agent', False), ('rep', False), ('customer', False)])
def test_who_may_post_a_question_to_wchq(role, ok):
    cache.clear()
    client, _user = _client(role)
    response = client.post('/wcapi/_manage/', {'action': 'post_qa_to_wchq', 'params': {}}, format='json')
    # Admitted, it answers about the missing document_id (400); refused, 403.
    assert response.status_code == (400 if ok else 403), response.content


@pytest.mark.parametrize('role', ['rep', 'customer'])
def test_a_rep_or_customer_still_may_not(role):
    client, _user = _client(role)
    assert _send(client)[0].status_code == 403


def test_an_agent_sends_as_before():
    client, _user = _client('agent')
    assert _send(client)[0].status_code == 200
