"""A customer sees and downloads their own documents published to them (Bill, 2026-11-29).

"We need customers to be able to view and download their own documents published at their
security_level." Theirs: the document's parent belongs to their organization (refs.links.customer,
stamped from the parent). Published: confidential 'public', security_level above 0 and within
the customer's ceiling (2). Blank is not published.
"""
import base64

import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.services import access

pytestmark = pytest.mark.django_db


def _portal_blocks():
    """The shipped portal block on this test database's document Setting, as an install gets it."""
    from apps.core.models.setting import Setting
    setting = Setting.objects.filter(purpose='wc:model', parent_model='document').first()
    config = dict(setting.config or {})
    acc = dict(config.get('access') or {})
    roles = dict(acc.get('roles') or {})
    for role in access.PORTAL_ORDER_ROLES:
        roles[role] = access.portal_customer_block('document')
    acc['roles'] = roles
    config['access'] = acc
    setting.config = config
    setting.save(update_fields=['config'])
    access.clear_cache()


@pytest.fixture
def orgs():
    from apps.orgs.models import Customer
    _portal_blocks()
    ours = Customer.objects.create(company='Our Customer')
    theirs = Customer.objects.create(company='Their Customer')
    return ours, theirs


def _login(customer, role='customer'):
    user = Contact.objects.create(email=f'{role}-{Contact.objects.count()}@example.com', role=role,
                                  customer_id=customer.pk)
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _invoice(customer):
    from apps.transactions.models import Invoice
    return Invoice.objects.create(customer_id=customer.pk, security_level=1)


def _document(parent, *, level=1, confidential='public'):
    """Saved through the door, as staff attach a document, so the behaviour stamps its owner."""
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    from apps.docs.models import Document
    body = base64.b64encode(b'their bytes').decode('ascii')
    doc = Document.objects.create(name='t.txt', mime_type='text/plain', target_model=parent._meta.model_name,
                                  record_id=parent.pk, security_level=level, confidential=confidential,
                                  config={'inline_content_b64': body})
    save_record(Actor.system(), {'name': 't.txt'}, model_key='document', record_id=doc.pk,
                expected_version=doc.version)
    doc.refresh_from_db()
    return doc


def _download(client, doc):
    from tests.helpers.athena import athena_clears
    athena_clears()                         # no stamp, no file: Athena's pass first (Bill, 2026-11-29)
    return client.get(f'/wcapi/document/{doc.pk}/download/')


def _listed(client):
    body = client.get('/wcapi/document/', {'limit': 100}).json()
    data = body.get('data', body)
    rows = data.get('results') or data.get('records') or [] if isinstance(data, dict) else data
    return {r['id'] for r in rows}


def test_the_parent_stamps_whose_document_it_is(orgs):
    ours, _ = orgs
    doc = _document(_invoice(ours))
    assert [e['id'] for e in doc.refs['links']['customer']] == [ours.pk]


@pytest.mark.parametrize('role', ['customer', 'buyer'])
def test_own_published_document_at_level_is_listed_and_downloads(orgs, role):
    ours, _ = orgs
    doc = _document(_invoice(ours), level=2)
    client = _login(ours, role)
    assert doc.pk in _listed(client)
    response = _download(client, doc)
    assert response.status_code == 200 and response.content == b'their bytes'


def test_another_organizations_document_is_not_theirs(orgs):
    ours, theirs = orgs
    doc = _document(_invoice(theirs))
    client = _login(ours)
    assert doc.pk not in _listed(client)
    assert _download(client, doc).status_code == 404


def test_above_their_level_is_not_served(orgs):
    ours, _ = orgs
    doc = _document(_invoice(ours), level=3)
    client = _login(ours)
    assert doc.pk not in _listed(client) and _download(client, doc).status_code == 404


def test_unpublished_level_zero_is_not_served(orgs):
    ours, _ = orgs
    doc = _document(_invoice(ours), level=0)
    assert _download(_login(ours), doc).status_code == 404


@pytest.mark.parametrize('confidential', ['internal', 'restricted', '', None])
def test_internal_or_blank_is_not_published(orgs, confidential):
    ours, _ = orgs
    doc = _document(_invoice(ours), confidential=confidential)
    client = _login(ours)
    assert doc.pk not in _listed(client) and _download(client, doc).status_code == 404


def test_a_document_on_their_customer_record_is_theirs(orgs):
    ours, _ = orgs
    doc = _document(ours)
    assert _download(_login(ours), doc).status_code == 200


def test_the_backfill_reports_then_stamps(orgs, backup_file):
    from io import StringIO
    from django.core.management import call_command
    from apps.docs.models import Document
    ours, _ = orgs
    inv = _invoice(ours)
    doc = Document.objects.create(name='old.pdf', target_model='invoice', record_id=inv.pk,
                                  security_level=1, confidential='public')
    out = StringIO()
    call_command('stamp_document_customers', stdout=out)
    doc.refresh_from_db()
    assert 'Would stamp 1' in out.getvalue() and '1 of them are published' in out.getvalue()
    assert not (doc.refs.get('links') or {}).get('customer')
    call_command('stamp_document_customers', '--apply', '--backup', backup_file, stdout=StringIO())
    doc.refresh_from_db()
    assert [e['id'] for e in doc.refs['links']['customer']] == [ours.pk]
    out = StringIO()
    call_command('stamp_document_customers', stdout=out)
    assert 'Would stamp 0' in out.getvalue()


def test_the_portal_lists_one_records_files(orgs):
    """The portal's Files dialog asks for one record's documents (target_model, record_id)."""
    ours, _ = orgs
    first, second = _invoice(ours), _invoice(ours)
    mine = _document(first)
    other = _document(second)
    body = _login(ours).get('/wcapi/document/', {'target_model': 'invoice', 'record_id': first.pk}).json()
    data = body.get('data', body)
    rows = data.get('results') or data.get('records') or [] if isinstance(data, dict) else data
    ids = {r['id'] for r in rows}
    assert mine.pk in ids and other.pk not in ids
