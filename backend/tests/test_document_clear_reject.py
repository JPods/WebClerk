"""document~clear and document~reject are Athena's alone (Bill, 2026-11-29)."""
import io
from unittest import mock

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.docs.models import Document
from apps.docs.services import document_sanitizer as san

pytestmark = pytest.mark.django_db
ATHENA = 'athena@test-instance.internal'


def _png() -> bytes:
    from PIL import Image
    out = io.BytesIO()
    Image.new('RGB', (4, 4), 'blue').save(out, format='PNG')
    return out.getvalue()


@pytest.fixture
def held(tmp_path, settings):
    settings.DATA_DIR = tmp_path
    settings.ATHENA_WC_EMAIL = ATHENA
    from tests.test_held_documents import review_on as _unused  # noqa: F401
    from apps.core.models import Setting
    sec = Setting.objects.filter(purpose='wc:security').first() or Setting(purpose='wc:security', name='Security')
    sec._setting_create_authorized = True
    sec.is_active, sec.config = True, {**(sec.config or {}), 'athena_document_review': True}
    sec.save()
    with mock.patch.object(san, 'clamav_scan', return_value=('clean', [])):
        admin = _client('admin')
        r = admin.post('/wcapi/upload/', {'file': SimpleUploadedFile('ok.png', _png(), content_type='image/png')},
                       format='multipart')
        yield Document.objects.get(pk=r.json()['data']['document_id'])


def _client(role, email=None):
    from tests.helpers.agents import role_or_mark
    user = Contact.objects.create(email=email or f'{role}-{Contact.objects.count()}@example.com', role=role,
                                  config=role_or_mark(email or ''))
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _athena():
    return _client('agent', ATHENA)


def test_an_admin_is_told_athena_clears_and_what_state_it_is_in(held):
    response = _client('admin').post(f'/wcapi/document/{held.pk}/clear/', {}, format='json')
    assert response.status_code == 403 and 'cleared by Athena' in response.json()['message']
    assert 'waiting for review' in response.json()['message']
    held.refresh_from_db()
    assert not held.downloadable


@pytest.mark.parametrize('role', ['accounting', 'warehouse'])
def test_no_other_person_clears_a_document(held, role):
    # A role that cannot see the (unpublished) document is told it is not found; none clears it.
    response = _client(role).post(f'/wcapi/document/{held.pk}/clear/', {}, format='json')
    assert response.status_code in (403, 404)
    held.refresh_from_db()
    assert not held.downloadable


def test_a_superuser_does_not_clear_either(held):
    client = APIClient()
    client.force_authenticate(user=Contact.objects.create(email='su@example.com', role='admin', is_superuser=True))
    assert client.post(f'/wcapi/document/{held.pk}/clear/', {}, format='json').status_code == 403


def test_athena_clears_a_file_that_passes_her_review_and_it_serves(held):
    from apps.docs.behaviours import DocumentBehaviour
    with mock.patch.object(DocumentBehaviour, 'before_clear', create=True) as before:
        response = _athena().post(f'/wcapi/document/{held.pk}/clear/', {}, format='json')
    assert response.status_code == 200, response.content
    assert before.call_count == 1
    held.refresh_from_db()
    assert held.downloadable and held.config['quarantine']['cleared_from'] == 'athena'
    assert _client('admin').get(f'/wcapi/document/{held.pk}/download/').status_code == 200


def test_athena_refuses_to_clear_a_file_that_fails_a_check(held):
    from apps.docs.views.upload_view import document_file
    with open(document_file(held), 'wb') as f:
        f.write(b'%PDF-1.4 this is not a png')        # the bytes no longer match the declared type
    response = _athena().post(f'/wcapi/document/{held.pk}/clear/', {}, format='json')
    assert response.status_code == 409 and 'image/png' in response.json()['message']
    held.refresh_from_db()
    assert not held.downloadable


def test_reject_keeps_the_record_and_never_serves_the_file(held):
    response = _athena().post(f'/wcapi/document/{held.pk}/reject/', {'reason': 'looks like a phishing page'},
                              format='json')
    assert response.status_code == 200, response.content
    held.refresh_from_db()
    assert held.review_state == 'refused' and not held.downloadable
    assert held.config['quarantine']['reason'] == 'looks like a phishing page'
    assert _client('admin').get(f'/wcapi/document/{held.pk}/download/').status_code == 403
    assert Document.objects.filter(pk=held.pk).exists()


def test_reject_needs_a_reason(held):
    assert _athena().post(f'/wcapi/document/{held.pk}/reject/', {}, format='json').status_code == 400
