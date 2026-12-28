"""Who did it comes from the login, never from the request (R-021, S2-111)."""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Action, Contact

pytestmark = pytest.mark.django_db


def _person(role, n=0):
    return Contact.objects.create(email=f'{role}-{n}-acted@example.com', role=role)


def _manage(user, action, **params):
    client = APIClient()
    client.force_authenticate(user=user)
    return client.post('/wcapi/_manage/', {'action': action, 'params': params}, format='json')


@pytest.mark.parametrize('action, params, log', [
    ('log_user_navigation', {'entries': [{'model': 'order', 'dt': 1}]}, 'navigation_log'),
    ('log_user_search', {'model': 'order', 'search_term': 'zz'}, 'search_log')])
def test_a_rep_writes_their_own_log_whoever_they_name(action, params, log):
    rep, other = _person('rep'), _person('sales')
    answer = _manage(rep, action, contact_id=other.pk, **params)
    assert answer.status_code == 200, answer.content
    rep.refresh_from_db(), other.refresh_from_db()
    assert len(rep.metadata[log]) == 1 and log not in (other.metadata or {})


def test_a_field_request_is_the_askers_own(monkeypatch):
    sent = []
    from apps.core.services import agent_bus
    monkeypatch.setattr(agent_bus, 'send_to_bus', lambda *a, **k: sent.append(a) or {'success': False})
    asker, other = _person('admin'), _person('sales')
    answer = _manage(asker, 'request_field_change', model='order', field='status', change_type='readonly', contact_id=other.pk)
    assert answer.status_code == 200, answer.content
    data = answer.json()['data']
    action = Action.objects.get(pk=data['action_id'])
    assert action.contact_id == asker.pk and action.metadata['field_change_request']['requested_by'] == asker.pk
    from apps.ai_assistant.models.alice import AliceObservation
    assert AliceObservation.objects.get(pk=data['observation_id']).contact_id == asker.pk
    assert sent[0][0] == asker.email and 'did not answer' in data['message']


def test_a_field_request_that_cannot_be_noted_is_not_half_filed(monkeypatch):
    from apps.ai_assistant.models.alice import AliceObservation

    def broken(*a, **k):
        raise RuntimeError('no table')
    monkeypatch.setattr(AliceObservation.objects, 'create', broken)
    assert _manage(_person('admin'), 'request_field_change', model='order', field='status', change_type='readonly').status_code == 500
    assert not Action.objects.filter(ida='FCR-order-status').exists()
