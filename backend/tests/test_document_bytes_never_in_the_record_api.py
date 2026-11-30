"""HOLE: the record API served a document's bytes (2026-11-29).

config.inline_content_b64 is the file itself (base64, often zlib). Any role whose view reached
config (an admin's @all) got it from GET /wcapi/document/<id>/ and the list, whatever the
download view decided: a file held in quarantine came back by the record API. It is never
served by the record API, to any role, list or single, however the fields are asked for. A
document's bytes go only through /wcapi/document/<id>/download/.
"""
import base64

import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.docs.models import Document

pytestmark = pytest.mark.django_db

BYTES = base64.b64encode(b'the file itself, held in quarantine').decode('ascii')


@pytest.fixture
def held():
    return Document.objects.create(name='held.txt', security_level=1, config={
        'inline_content_b64': BYTES, 'inline_encoding': 'base64',
        'quarantine': {'status': 'sanitized', 'sanitized': True, 'athena_required': True}})


def _admin():
    client = APIClient()
    client.force_authenticate(user=Contact.objects.create(email='bytes-admin@example.com', role='admin'))
    return client


@pytest.mark.parametrize('ask', [
    lambda c, d: c.get(f'/wcapi/document/{d.pk}/'),
    lambda c, d: c.get('/wcapi/document/', {'limit': 50}),
    lambda c, d: c.get('/wcapi/document/', {'limit': 50, 'fields': 'id,config'}),
    lambda c, d: c.get('/wcapi/document/', {'limit': 50, 'fields': 'config.inline_content_b64'}),
    lambda c, d: c.get(f'/wcapi/document/{d.pk}/', {'fields': 'config'}),
])
def test_no_record_api_answer_carries_the_bytes(held, ask):
    response = ask(_admin(), held)
    assert response.status_code == 200, response.content
    assert BYTES.encode() not in response.content and b'inline_content_b64' not in response.content


def test_the_download_still_serves_a_cleared_file():
    doc = Document.objects.create(name='ok.txt', security_level=1,
                                  config={'inline_content_b64': base64.b64encode(b'ok').decode('ascii')})
    from tests.helpers.athena import athena_clears
    athena_clears()
    assert _admin().get(f'/wcapi/document/{doc.pk}/download/').content == b'ok'
