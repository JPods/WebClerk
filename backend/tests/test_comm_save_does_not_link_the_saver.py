"""A phone, address, email or domain saved through the door belongs to the contact it names, never to the
person who typed it (L1-001). Contact.rebuild_communication_cache is the one writer of a contact's list."""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from tests.utils import wcapi_save

VALUES = {'phone': {'number': '+12175550100'}, 'address': {'address1': '1 Main St', 'city': 'Springfield'},
          'email': {'email': 'kept@example.com'}, 'domain': {'path': 'example.com'}}
EDITS = {'phone': {'number': '+12175550101'}, 'address': {'city': 'Shelbyville'},
         'email': {'name': 'work'}, 'domain': {'path': 'example.org'}}


@pytest.mark.django_db
@pytest.mark.parametrize('kind', sorted(VALUES))
def test_a_record_saved_for_a_customer_is_not_linked_to_the_clerk(kind):
    clerk = Contact.objects.create(email='clerk@example.com', name_first='Clerk', role='admin', is_staff=True)
    owner = Contact.objects.create(email='owner@example.com', name_first='Owner')
    clerk.refresh_from_db()
    before = (clerk.refs, clerk.version)
    client = APIClient()
    client.force_authenticate(user=clerk)

    made = wcapi_save(client, {'model_name': kind, 'contact_id': owner.pk, **VALUES[kind]}, format='json')
    assert made.status_code == 200, made.content
    record_id = made.json()['data']['id']
    again = client.put(f'/wcapi/{kind}/{record_id}/', EDITS[kind], format='json')    # an edit, as a confirm makes
    assert again.status_code == 200, again.content

    clerk.refresh_from_db()
    owner.refresh_from_db()
    assert (clerk.refs, clerk.version) == before, 'the person who typed it is unchanged'
    assert [e['id'] for e in owner.refs['links'][kind]][-1] == record_id, 'the owner lists it'
    record = again.json()['data']['record']
    assert clerk.pk not in [e.get('id') for e in (record.get('refs') or {}).get('links', {}).get('contact', [])]


@pytest.mark.django_db
@pytest.mark.parametrize('kind', ['phone', 'email'])
def test_a_persons_own_record_from_the_profile_page_is_theirs_because_it_names_them(kind):
    """/profile sends contact_id, the signed-in person (frontend api/userProfile.ts). Sent without it,
    the record is nobody's: nothing guesses an owner from who saved."""
    me = Contact.objects.create(email='me@example.com', name_first='Me', role='admin', is_staff=True)
    client = APIClient()
    client.force_authenticate(user=me)
    made = wcapi_save(client, {'model_name': kind, 'contact_id': me.pk, **VALUES[kind]}, format='json')
    assert made.status_code == 200, made.content
    me.refresh_from_db()
    assert made.json()['data']['id'] in [e['id'] for e in me.refs['links'][kind]]
    loose = wcapi_save(client, {'model_name': kind, **EDITS[kind]}, format='json')
    if loose.status_code == 200:
        me.refresh_from_db()
        assert loose.json()['data']['id'] not in [e['id'] for e in me.refs['links'][kind]]
