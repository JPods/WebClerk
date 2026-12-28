"""Customers upload documents of reasonable count and size (Bill, 2026-11-29), and two holes close.

Bill: "Customers need to be able to upload documents of reasonable count and sizes. Example,
images of a broken serialized item." The limits are company policy (company profile
config.portal_uploads); every upload still goes quarantine -> check -> move.

The holes (found building this): any login attached an upload to any record without the record
being checked; and an upload whose bytes matched any existing document handed back that
document's id, name and url, whoever's it was.
"""
import io
from unittest import mock

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.docs.services import document_sanitizer as san

pytestmark = pytest.mark.django_db


def _png(color='red') -> bytes:
    from PIL import Image
    out = io.BytesIO()
    Image.new('RGB', (4, 4), color).save(out, format='PNG')
    return out.getvalue()


@pytest.fixture
def box(tmp_path, settings):
    settings.DATA_DIR = tmp_path
    from tests.test_customer_documents import _portal_blocks
    _portal_blocks()
    with mock.patch.object(san, 'clamav_scan', return_value=('clean', [])):
        yield


@pytest.fixture
def ours():
    from apps.orgs.models import Customer
    return Customer.objects.create(company='Our Customer')


def _login(role, customer=None, **extra):
    user = Contact.objects.create(email=f'{role}-{Contact.objects.count()}@example.com', role=role,
                                  customer_id=getattr(customer, 'pk', None), **extra)
    client = APIClient()
    client.force_authenticate(user=user)
    return client, user


def _upload(client, parent=None, name='broken.png', content=None, mime='image/png'):
    data = {'file': SimpleUploadedFile(name, content if content is not None else _png(), content_type=mime)}
    if parent is not None:
        data.update(target_model=parent._meta.model_name, parent_id=parent.pk)
    return client.post('/wcapi/upload/', data, format='multipart')


def _invoice(customer):
    from apps.transactions.models import Invoice
    return Invoice.objects.create(customer_id=customer.pk, security_level=1)


def _message(response):
    body = response.json()
    return (body.get('message') or '') + str(body.get('error') or '') + str(body.get('detail') or '')


# ── the holes ───────────────────────────────────────────────────────────

def test_a_customer_cannot_attach_to_another_organizations_record(box, ours):
    from apps.orgs.models import Customer
    theirs = Customer.objects.create(company='Their Customer')
    client, _ = _login('customer', ours)
    response = _upload(client, _invoice(theirs))
    assert response.status_code == 404, response.content


def test_a_login_with_no_role_cannot_attach_to_a_record(box, ours):
    client, _ = _login('user')
    assert _upload(client, _invoice(ours)).status_code == 403


def test_a_duplicate_does_not_hand_back_someone_elses_document(box, ours):
    from apps.docs.models import Document
    admin, _ = _login('admin')
    content = _png('blue')
    secret = _upload(admin, content=content, name='their-secret-plan.png').json()
    secret_id = secret.get('data', secret)['document_id']
    client, _ = _login('customer', ours)
    response = _upload(client, _invoice(ours), content=content)
    body = response.json()
    data = body.get('data', body)
    assert response.status_code == 201, response.content
    assert data['document_id'] != secret_id and 'their-secret-plan' not in str(body)
    assert Document.objects.filter(checksum=Document.objects.get(pk=secret_id).checksum).count() == 2


def test_a_duplicate_the_uploader_can_see_is_reused(box, ours):
    client, _ = _login('admin')
    content = _png('green')
    first = _upload(client, content=content).json()
    again = _upload(client, content=content).json()
    assert again.get('data', again)['is_duplicate'] is True
    assert again.get('data', again)['document_id'] == first.get('data', first)['document_id']


# ── what a customer may upload ──────────────────────────────────────────

def test_a_customer_uploads_a_photo_to_their_invoice_and_sees_it(box, ours):
    from apps.docs.models import Document
    client, _ = _login('customer', ours)
    response = _upload(client, _invoice(ours))
    assert response.status_code == 201, response.content
    doc = Document.objects.get(pk=response.json().get('data', response.json())['document_id'])
    assert doc.config['quarantine']['status'] == 'sanitized'          # held for Athena
    assert (doc.confidential, doc.security_level) == ('public', 1)
    assert [e['id'] for e in doc.refs['links']['customer']] == [ours.pk]
    assert client.get(f'/wcapi/document/{doc.pk}/download/').status_code == 403
    from django.conf import settings
    from apps.docs.services import athena_pass
    settings.ATHENA_WC_EMAIL = 'athena@uploads-test.internal'
    Contact.objects.create(email='athena@uploads-test.internal', role='agent', config={'agent': {'key': 'athena'}})
    athena_pass.run()
    assert client.get(f'/wcapi/document/{doc.pk}/download/').status_code == 200


def test_a_customer_names_the_record_the_upload_is_for(box, ours):
    client, _ = _login('customer', ours)
    response = _upload(client)
    assert response.status_code == 400
    assert 'record' in _message(response).lower()


def test_only_images_and_pdf(box, ours):
    client, _ = _login('customer', ours)
    response = _upload(client, _invoice(ours), name='notes.txt', content=b'hello', mime='text/plain')
    assert response.status_code == 415, response.content
    assert 'PDF' in _message(response) and 'image' in _message(response).lower()


def _limits(**kw):
    from apps.core.models import Setting
    company, _ = Setting.objects.get_or_create(purpose='wc:company_profile', defaults={'name': 'Company', 'config': {}})
    config = dict(company.config or {})
    config['portal_uploads'] = kw
    company.config = config
    company.is_active = True
    company.save()                     # the profile signal clears its cache


def test_over_the_size_limit_is_refused_with_the_limit(box, ours):
    _limits(max_mb=0.001)
    client, _ = _login('customer', ours)
    response = _upload(client, _invoice(ours), content=_png() + b'\0' * 2048)
    assert response.status_code == 413, response.content
    assert 'MB' in _message(response)


def test_over_the_per_record_limit_is_refused(box, ours):
    _limits(per_record=2)
    client, _ = _login('customer', ours)
    inv = _invoice(ours)
    for color in ('red', 'blue'):
        assert _upload(client, inv, content=_png(color)).status_code == 201
    response = _upload(client, inv, content=_png('green'))
    assert response.status_code == 429, response.content
    assert '2 files' in _message(response)


def test_over_the_daily_limit_is_refused(box, ours):
    _limits(per_contact_per_day=2)
    client, _ = _login('customer', ours)
    for color in ('red', 'blue'):
        assert _upload(client, _invoice(ours), content=_png(color)).status_code == 201
    response = _upload(client, _invoice(ours), content=_png('green'))
    assert response.status_code == 429, response.content
    assert '2 files a day' in _message(response)


def test_staff_are_not_held_to_portal_limits(box, ours):
    _limits(per_record=1)
    client, _ = _login('admin')
    inv = _invoice(ours)
    for color in ('red', 'blue'):
        assert _upload(client, inv, content=_png(color)).status_code == 201
