"""contact~delink: the one way a contact is taken off its customer (Bill, 2026-12-09)."""
import uuid

import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.orgs.models import OrgBase

pytestmark = pytest.mark.django_db


def _delink(contact, body):
    admin = Contact.objects.create(email=f'admin-{uuid.uuid4().hex[:8]}@example.com', role='admin')
    client = APIClient()
    client.force_authenticate(user=admin)
    return client.post(f'/wcapi/contact/{contact.pk}/delink/', body, format='json')


def _linked():
    org = OrgBase.objects.create(company='Riverside', org_type='customer')
    Contact.objects.create(name_first='Livy', name_last='Clemens', customer_id=org.pk)   # the first is its primary
    contact = Contact.objects.create(name_first='Mark', name_last='Twain', customer_id=org.pk)
    return org, contact


def test_delink_takes_the_contact_off_its_customer():
    org, contact = _linked()
    assert Contact.objects.get(pk=contact.pk).company == 'Riverside'
    done = _delink(contact, {'model': 'customer'})
    assert done.status_code == 200, done.content
    contact = Contact.objects.get(pk=contact.pk)
    assert contact.customer_id is None and contact.company == ''


def test_delink_refuses_a_contact_that_is_not_linked():
    contact = Contact.objects.create(name_first='Mark', name_last='Twain')
    refused = _delink(contact, {'model': 'customer'})
    assert refused.status_code == 409 and b'not_linked' in refused.content


def test_delink_refuses_the_customers_primary_contact_with_what_to_do():
    org, contact = _linked()
    OrgBase.objects.filter(pk=org.pk).update(contact_id=contact.pk)
    refused = _delink(contact, {'model': 'customer'})
    assert refused.status_code == 409 and b'primary_contact' in refused.content
    assert Contact.objects.get(pk=contact.pk).customer_id == org.pk


def test_delink_names_what_it_is_taken_off():
    _, contact = _linked()
    assert _delink(contact, {}).status_code == 400


def _save(contact, values):
    admin = Contact.objects.create(email=f'admin-{uuid.uuid4().hex[:8]}@example.com', role='admin')
    client = APIClient()
    client.force_authenticate(user=admin)
    return client.put(f'/wcapi/contact/{contact.pk}/', values, format='json')


@pytest.mark.parametrize('value, status, says', [(0, 400, b'Delink from customer'), ('', 409, b'delink_first'), ('other', 409, b'delink_first')])
def test_a_save_neither_clears_nor_moves_a_contacts_customer(value, status, says):
    """Bill, 2026-12-10 (Q111): the delink command is the only way off."""
    org, contact = _linked()
    other = OrgBase.objects.create(company='Hannibal', org_type='customer')
    refused = _save(contact, {'customer': other.pk if value == 'other' else value})
    assert refused.status_code == status and says in refused.content, refused.content
    assert Contact.objects.get(pk=contact.pk).customer_id == org.pk


def test_the_form_is_told_which_of_a_contacts_links_a_save_does_not_move():
    """The form offered to unlock the customer and the save then refused it (live walk 2027-01-01)."""
    org, contact = _linked()
    admin = Contact.objects.create(email=f'admin-{uuid.uuid4().hex[:8]}@example.com', role='admin')
    client = APIClient()
    client.force_authenticate(user=admin)

    def locked(pk):
        return client.get(f'/wcapi/contact/{pk}/').json()['data']['locked']
    assert locked(contact.pk) == ['customer']
    assert locked(Contact.objects.create(name_first='Sam', name_last='Clemens').pk) == []


def test_a_save_fills_an_empty_customer_and_leaves_a_set_one_alone():
    org = OrgBase.objects.create(company='Riverside', org_type='customer')
    contact = Contact.objects.create(name_first='Mark', name_last='Twain')
    assert _save(contact, {'customer': org.pk}).status_code == 200
    assert Contact.objects.get(pk=contact.pk).customer_id == org.pk
    assert _save(contact, {'customer': org.pk, 'name_first': 'Sam'}).status_code == 200
    # A null is not a value to the door: nothing is cleared.
    assert _save(contact, {'customer': None}).status_code == 200
    assert Contact.objects.get(pk=contact.pk).customer_id == org.pk


def test_the_first_contact_made_in_a_customer_becomes_its_primary_and_fills_it():
    """Bill, 2026-12-10: "with the first contact added to a new customer, the customer
    attention, email, ... should auto populate from the contact record"."""
    from apps.core.services import verbs
    from apps.core.services.door import Actor
    org = OrgBase.objects.create(company='Someday, Inc.', org_type='customer')
    first = verbs.run(Actor.system(), 'new', 'contact', {'_parent': {'model': 'customer', 'id': org.pk}}).obj
    assert OrgBase.objects.get(pk=org.pk).contact_id == first.pk
    verbs.run(Actor.system(), 'save', 'contact',
              {'id': first.pk, 'name_first': 'Mark', 'name_last': 'Twain', 'email': 'mark@example.com'})
    org = OrgBase.objects.get(pk=org.pk)
    assert org.attention == 'Mark Twain' and org.email == 'mark@example.com'
    second = verbs.run(Actor.system(), 'new', 'contact', {'_parent': {'model': 'customer', 'id': org.pk}}).obj
    verbs.run(Actor.system(), 'save', 'contact', {'id': second.pk, 'name_first': 'Sam', 'name_last': 'Clemens'})
    org = OrgBase.objects.get(pk=org.pk)
    assert org.contact_id == first.pk and org.attention == 'Mark Twain'
