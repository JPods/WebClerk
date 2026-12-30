"""A record born under an Action carries the Action and its serial in refs.links, written by the
door (the lead, 2026-11-29; Bill: "That action record may trigger purchases, workorder, cash,
return ... the primary serial management is an action")."""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.models.action import Action

pytestmark = pytest.mark.django_db


@pytest.fixture
def service():
    from apps.products.models import Serial
    from common.denorm_registry import link_entry
    serial = Serial.objects.create(serial_ida='SN-HUB', status='in-service', security_level=1)
    action = Action.objects.create(purpose='serial-service', status='open', security_level=1,
                                   refs={'links': {'serial': [link_entry(serial, 'serial')]}})
    return action, serial


def _client(role='admin'):
    user = Contact.objects.create(email=f'{role}-{Contact.objects.count()}@example.com', role=role)
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _links(model, pk, bucket):
    from django.apps import apps as dj
    from apps.core.services.door import resolve_model
    cls = resolve_model(model)[0]
    return [e['id'] for e in (((cls.objects.get(pk=pk).refs or {}).get('links') or {}).get(bucket) or [])]


@pytest.mark.parametrize('model', ['purchase', 'workorder', 'invoice'])
def test_a_document_made_from_the_action_carries_the_action_and_the_serial(service, model):
    action, serial = service
    response = _client().post(f'/wcapi/{model}/', {'_parent': {'link': 'action', 'id': action.pk}}, format='json')
    assert response.status_code in (200, 201), response.content
    body = response.json()['data']
    pk = body.get('id') or body.get('record', {}).get('id')
    assert _links(model, pk, 'action') == [action.pk] and _links(model, pk, 'serial') == [serial.pk]


def test_the_links_are_the_doors_not_the_bodys(service):
    action, _serial = service
    response = _client().post('/wcapi/purchase/', {'_parent': {'link': 'action', 'id': action.pk},
                                                   'refs': {'links': {'serial': [{'id': 999}]}}}, format='json')
    assert response.status_code == 400 and 'new_takes_no_values' in str(response.content)


def test_a_parent_that_does_not_exist_is_refused(service):
    response = _client().post('/wcapi/purchase/', {'_parent': {'link': 'action', 'id': 999999}}, format='json')
    assert response.status_code == 404 and 'parent_not_found' in str(response.content)


def test_a_parent_the_caller_cannot_read_is_refused(service):
    action, _serial = service
    from apps.core.services import access
    from tests.test_order_commands import _grant
    # A rep reads only the Actions that link them (the shipped scope); this one does not.
    _grant('action', 'rep', {'view': ['id', 'status'], 'edit': [], 'create': True,
                             'scope': access.listed_in_links('rep')})
    response = _client('rep').post('/wcapi/purchase/', {'_parent': {'link': 'action', 'id': action.pk}}, format='json')
    assert response.status_code == 404 and 'not one you can read' in response.json()['message']


def test_parent_names_one_way_only(service):
    action, _serial = service
    response = _client().post('/wcapi/purchase/', {'_parent': {'link': 'action', 'field': 'vendor_id', 'id': action.pk}},
                              format='json')
    assert response.status_code == 400 and 'carrier_signal' in str(response.content)
