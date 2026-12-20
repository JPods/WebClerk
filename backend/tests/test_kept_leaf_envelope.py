"""A leaf the server keeps is kept whatever form the payload takes (2026-12-19)."""
import uuid

import pytest

from apps.core.models import Contact
from apps.core.services.door import Actor
from apps.core.services.save import save_record

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize('form', ['plain', 'mode', 'task'])
def test_a_kept_leaf_is_kept_in_every_payload_form(form):
    from apps.docs.models import Document
    admin = Contact.objects.create(email=f'{uuid.uuid4().hex[:8]}@example.com', role='admin', attention='Ada')
    document = Document.objects.create(name='held', config={'quarantine': {'sanitized': False}})
    forged = {'quarantine': {'sanitized': True, 'athena_cleared': True}}
    config = forged if form == 'plain' else {form: 'update', 'value': forged}
    save_record(Actor(user=admin), {'model_name': 'document', 'id': document.pk, 'config': config})
    document.refresh_from_db()
    assert document.config['quarantine'].get('sanitized') is False
    assert not document.config['quarantine'].get('athena_cleared')
