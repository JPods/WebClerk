"""A document's quarantine state is kept through the door by one writer (L7c-022)."""
import re
from pathlib import Path

import pytest

from apps.docs.models import Document
from apps.docs.services import document_stamp, quarantine_state

APPS = Path(__file__).resolve().parents[1] / 'apps' / 'docs'


WRITERS = ('views/upload_view.py', 'services/document_sanitizer.py', 'services/athena_pass.py',
           'services/document_stamp.py', 'services/document_commands.py')


@pytest.mark.parametrize('name', WRITERS)
def test_no_writer_of_the_state_goes_past_the_door(name):
    assert not re.search(r"\.update\(config=|doc\.save\(", (APPS / name).read_text())


@pytest.mark.django_db
def test_a_failed_stamp_is_kept_by_a_door_save_and_the_old_stamp_is_gone():
    doc = Document.objects.create(name='a.txt', config={'domain': 'x', 'quarantine': {
        'status': 'cleared', 'athena_cleared': True, 'sanitized': True, 'stamp': {'sig': 'old'}}})
    version = doc.version
    document_stamp.hold_again(doc, 'bytes_changed')
    stored = Document.objects.get(pk=doc.pk)
    q = stored.config['quarantine']
    assert (q['status'], q['athena_cleared'], q['stamp_failed']) == ('sanitized', False, 'bytes_changed')
    assert 'stamp' not in q and stored.config['domain'] == 'x' and stored.version > version
    assert doc.config == stored.config


@pytest.mark.django_db
def test_an_unknown_leaf_is_refused():
    doc = Document.objects.create(name='a.txt', config={'quarantine': {'status': 'pending'}})
    with pytest.raises(ValueError):
        quarantine_state.keep(doc, {'status': 'cleared', 'athena_clear': True})
    doc.refresh_from_db()
    assert doc.config['quarantine']['status'] == 'pending'
