"""Document delete asks the door, not its own rule (found 2026-11-29 building seed_demo_documents).

The view let through the Django is_staff flag (a security level, not authority) or an "owner"
read as config.owner_id or doc.record_id — the parent record's id compared with a contact's, the
same mistake download had (audit H4). So an admin without the flag was refused, and a login
whose contact id happened to equal the parent's id passed. Now delete_record decides: the row
must be visible and the role must delete documents.
"""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.docs.models import Document

pytestmark = pytest.mark.django_db


def _client(role, **extra):
    user = Contact.objects.create(email=f'{role}-{Contact.objects.count()}@example.com', role=role, **extra)
    client = APIClient()
    client.force_authenticate(user=user)
    return client, user


def _delete(client, doc):
    return client.delete(f'/wcapi/document/{doc.pk}/delete/')


def test_an_admin_without_the_staff_flag_deletes():
    client, _ = _client('admin')
    doc = Document.objects.create(name='a.txt', security_level=1)
    assert _delete(client, doc).status_code == 200
    assert not Document.objects.filter(pk=doc.pk).exists()


def test_a_login_whose_id_matches_the_parent_id_is_not_an_owner():
    client, user = _client('customer')
    doc = Document.objects.create(name='b.txt', target_model='invoice', record_id=user.pk, security_level=1)
    response = _delete(client, doc)
    assert response.status_code in (403, 404), response.content
    assert Document.objects.filter(pk=doc.pk).exists()


def test_the_staff_flag_alone_is_not_authority():
    client, _ = _client('warehouse', is_staff=True)
    doc = Document.objects.create(name='c.txt', security_level=1)
    response = _delete(client, doc)
    assert response.status_code in (403, 404), response.content
    assert Document.objects.filter(pk=doc.pk).exists()
