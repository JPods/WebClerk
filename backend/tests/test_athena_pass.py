"""Athena's pass: each held document is cleared or rejected by her review, as the Athena login."""
from io import StringIO

import pytest
from django.core.management import call_command

from apps.core.models import Contact
from apps.docs.models import Document
from apps.docs.services import athena_pass

pytestmark = pytest.mark.django_db
ATHENA = 'athena@test-instance.internal'
PNG = b'\x89PNG\r\n\x1a\n' + b'\0' * 32


def _held(tmp_path, name, content, mime, status='sanitized'):
    path = tmp_path / 'quarantine' / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return Document.objects.create(name=name, mime_type=mime, security_level=0,
                                   path={'storage': 'quarantine', 'key': f'quarantine/{name}'},
                                   config={'quarantine': {'status': status, 'sanitized': status == 'sanitized',
                                                          'athena_required': True, 'athena_cleared': False}})


@pytest.fixture
def world(tmp_path, settings):
    settings.DATA_DIR = tmp_path
    settings.ATHENA_WC_EMAIL = ATHENA
    good = _held(tmp_path, 'ok.png', PNG, 'image/png')
    bad = _held(tmp_path, 'fake.png', b'%PDF-1.4 not a png', 'image/png')
    pending = _held(tmp_path, 'scan.pdf', b'%PDF-1.4\n%%EOF', 'application/pdf', status='pending')
    return good, bad, pending


def test_with_no_athena_login_everything_stays_held(world):
    out = athena_pass.run()
    assert out['athena'] is False and 'stay held' in out['note']
    assert not any(d.downloadable for d in Document.objects.all())


def test_the_pass_clears_what_passes_and_rejects_what_fails_as_athena(world):
    good, bad, pending = world
    athena = Contact.objects.create(email=ATHENA, role='agent')
    out = athena_pass.run()
    assert [r['id'] for r in out['cleared']] == [good.pk] and [r['id'] for r in out['rejected']] == [bad.pk]
    good.refresh_from_db(); bad.refresh_from_db(); pending.refresh_from_db()
    assert good.downloadable and good.config['quarantine']['athena_reviewer'] == athena.pk
    assert bad.review_state == 'refused' and 'image/png' in bad.config['quarantine']['reason']
    assert pending.review_state == 'waiting_for_check'          # still waits for the upload checks


def test_the_command_reports_first_and_applies_on_word(world):
    good, bad, _ = world
    Contact.objects.create(email=ATHENA, role='agent')
    out = StringIO()
    call_command('athena_pass', stdout=out)
    assert 'would be cleared' in out.getvalue() and 'would be rejected' in out.getvalue()
    good.refresh_from_db()
    assert not good.downloadable
    call_command('athena_pass', '--apply', stdout=StringIO())
    good.refresh_from_db()
    assert good.downloadable


def test_the_pass_is_scheduled():
    from django.conf import settings
    assert settings.CELERY_BEAT_SCHEDULE['athena-document-pass']['task'] == \
        'apps.ai_assistant.tasks.athena_document_pass_task'
