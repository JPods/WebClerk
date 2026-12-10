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
