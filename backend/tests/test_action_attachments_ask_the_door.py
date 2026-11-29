"""An action's attachments list asks the door about each document (the lead, 2026-11-29).

The action detail and list carried every attached document's name, type, size and path, whether
the viewer could see that document or not: a name leaked to someone who could not open the record.
Now each attachment is one the viewer's door shows them, or it is left out.
"""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Action, Contact
from apps.docs.models import Document, LinkageEntry

pytestmark = pytest.mark.django_db


def _attach(action, *docs):
    """One group per action (a record is in one group), every document in it."""
    group = LinkageEntry.next_group_id()
    LinkageEntry.objects.create(group_id=group, model_name='action', record_id=action.pk, purpose='attachment')
    for doc in docs:
        LinkageEntry.objects.create(group_id=group, model_name='document', record_id=doc.pk, purpose='attachment')


@pytest.fixture
def setup():
    from apps.orgs.models import Customer
    from tests.test_customer_documents import _portal_blocks
    _portal_blocks()
    ours = Customer.objects.create(company='Attach Customer')
    link = [{'id': ours.pk}]
    action = Action.objects.create(action={'en': 'help'}, refs={'links': {'customer': link}}, security_level=1)
    public = Document.objects.create(name='shared-photo.png', security_level=1, confidential='public',
                                     refs={'links': {'customer': link}})
    internal = Document.objects.create(name='STAFF-ONLY-NOTES.pdf', security_level=1, confidential='internal')
    _attach(action, public, internal)
    customer = Contact.objects.create(email='attach-cust@example.com', role='customer', customer_id=ours.pk)
    client = APIClient()
    client.force_authenticate(user=customer)
    return client, action


def test_a_customer_does_not_see_a_staff_only_attachments_name(setup):
    client, action = setup
    for response in (client.get(f'/wcapi/action/{action.pk}/'), client.get('/wcapi/action/', {'limit': 50})):
        assert response.status_code == 200, response.content
        assert b'STAFF-ONLY-NOTES' not in response.content


def test_an_admin_still_sees_both(setup):
    _client, action = setup
    admin = APIClient()
    admin.force_authenticate(user=Contact.objects.create(email='attach-admin@example.com', role='admin'))
    body = admin.get('/wcapi/action/', {'limit': 50}).content     # the list carries attachments
    assert b'STAFF-ONLY-NOTES' in body and b'shared-photo' in body
