"""A text value too long for its column is refused with coaching, never a 500 (Bill, 2026-12-11:
a phone's country code typed as "United States")."""
import uuid

import pytest
from rest_framework.test import APIClient

from apps.communications.models import Phone
from apps.core.models import Contact

pytestmark = pytest.mark.django_db


def _client():
    admin = Contact.objects.create(email=f'admin-{uuid.uuid4().hex[:8]}@example.com', role='admin')
    client = APIClient()
    client.force_authenticate(user=admin)
    return client


def test_a_country_code_too_long_is_refused_naming_the_field_and_its_room():
    client = _client()
    contact = Contact.objects.create(name_first='Mark', name_last='Twain')
    made = client.post('/wcapi/phone/', {'_parent': {'model': 'contact', 'id': contact.pk}}, format='json')
    assert made.status_code == 200, made.content
    phone_id = made.json()['data']['id']
    refused = client.put(f'/wcapi/phone/{phone_id}/',
                         {'number': '7075550100', 'country_code': 'Atlantis'}, format='json')
    assert refused.status_code == 400, refused.content
    body = refused.json()
    assert body['error']['code'] == 'value_too_long'
    assert 'country_code holds 5 characters' in body['message'] and '+1' in body['message']
    assert Phone.objects.get(pk=phone_id).number == ''        # nothing of the refused save is kept


def test_a_value_that_fits_saves():
    client = _client()
    contact = Contact.objects.create(name_first='Mark', name_last='Twain')
    phone_id = client.post('/wcapi/phone/', {'_parent': {'model': 'contact', 'id': contact.pk}},
                           format='json').json()['data']['id']
    saved = client.put(f'/wcapi/phone/{phone_id}/',
                       {'number': '7075550100', 'name': 'cell', 'country_code': '+1'}, format='json')
    assert saved.status_code == 200, saved.content
    phone = Phone.objects.get(pk=phone_id)
    assert (phone.name, phone.country_code) == ('cell', '+1')


@pytest.mark.parametrize('typed, code, number, country_code', [
    ('6124144211', '', '+16124144211', '+1'),
    ('+1612.414.4211', '', '+16124144211', '+1'),
    ('(612) 414-4211', 'United States', '+16124144211', '+1'),
    ('1-612-414-4211', 'US', '+16124144211', '+1'),
    ('612.414.4211 ext 12', '1', '+16124144211 x12', '+1'),
    ('+44 20 7946 0958', '+1', '+442079460958', '+44'),     # a + number names its own country
    ('414-4211', '', '414-4211', '+1'),                      # cannot be read: kept as typed
])
def test_a_typed_number_is_repaired_not_refused(typed, code, number, country_code):
    client = _client()
    contact = Contact.objects.create(name_first='Mark', name_last='Twain')
    phone_id = client.post('/wcapi/phone/', {'_parent': {'model': 'contact', 'id': contact.pk}},
                           format='json').json()['data']['id']
    body = {'number': typed, **({'country_code': code} if code else {})}
    saved = client.put(f'/wcapi/phone/{phone_id}/', body, format='json')
    assert saved.status_code == 200, saved.content
    phone = Phone.objects.get(pk=phone_id)
    assert (phone.number, phone.country_code) == (number, country_code)
