"""Athena's pass: each held document is cleared or rejected by her review, as the Athena login."""
from io import StringIO

import pytest
from django.core.management import call_command

from apps.core.models import Contact
from apps.docs.models import Document
from apps.docs.services import athena_pass

pytestmark = pytest.mark.django_db
ATHENA = 'athena@test-instance.internal'


def _real_png():
    from PIL import Image
    from io import BytesIO
    out = BytesIO()
    Image.new('RGB', (4, 4)).save(out, 'PNG')
    return out.getvalue()


PNG = _real_png()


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
    athena = Contact.objects.create(email=ATHENA, role='agent', config={'agent': {'key': 'athena'}})
    out = athena_pass.run()
    assert [r['id'] for r in out['cleared']] == [good.pk] and [r['id'] for r in out['rejected']] == [bad.pk]
    good.refresh_from_db(); bad.refresh_from_db(); pending.refresh_from_db()
    assert good.downloadable and good.config['quarantine']['athena_reviewer'] == athena.pk
    assert bad.review_state == 'refused' and 'image/png' in bad.config['quarantine']['reason']
    assert pending.review_state == 'waiting_for_check'          # still waits for the upload checks


def test_one_document_that_fails_is_recorded_and_the_rest_go_on(world, tmp_path, caplog):
    """A picture stored inside an old record, over the size limit for config, stopped every pass."""
    import base64
    good, bad, _ = world
    Contact.objects.create(email=ATHENA, role='agent', config={'agent': {'key': 'athena'}})
    stuck = Document.objects.create(name='old.png', mime_type='image/png', security_level=0)
    content = base64.b64encode(_real_png() + b'\0' * 100_000).decode()
    Document.objects.filter(pk=stuck.pk).update(path={'storage': 'inline'}, config={
        'inline_content_b64': content, 'quarantine': {'status': 'sanitized', 'sanitized': True}})
    after = _held(tmp_path, 'after.png', PNG, 'image/png')
    out = athena_pass.run()
    assert [r['id'] for r in out['failed']] == [stuck.pk] and 'its limit is' in out['failed'][0]['error']
    assert [r['id'] for r in out['cleared']] == [good.pk, after.pk]
    assert [r['id'] for r in out['rejected']] == [bad.pk]
    stuck.refresh_from_db()
    assert not stuck.downloadable and stuck.config['inline_content_b64'] == content     # held, untouched
    assert f'document {stuck.pk} could not be reviewed' in caplog.text


def test_an_old_document_whose_check_breaks_does_not_stop_the_rest(world, monkeypatch):
    good, _, _ = world
    Contact.objects.create(email=ATHENA, role='agent', config={'agent': {'key': 'athena'}})
    monkeypatch.setattr(athena_pass, 'waiting_legacy', lambda: [Document.objects.create(name='broken')])
    monkeypatch.setattr(athena_pass, 'admit_legacy', lambda doc: 1 / 0)
    out = athena_pass.run()
    assert 'ZeroDivisionError' in out['failed'][0]['error']
    assert [r['id'] for r in out['cleared']] == [good.pk]


def test_the_command_reports_first_and_applies_on_word(world, backup_file):
    good, bad, _ = world
    Contact.objects.create(email=ATHENA, role='agent', config={'agent': {'key': 'athena'}})
    out = StringIO()
    call_command('athena_pass', stdout=out)
    assert 'would be cleared' in out.getvalue() and 'would be rejected' in out.getvalue()
    good.refresh_from_db()
    assert not good.downloadable
    call_command('athena_pass', '--apply', '--backup', backup_file, stdout=StringIO())
    good.refresh_from_db()
    assert good.downloadable


def test_the_pass_is_scheduled():
    from django.conf import settings
    assert settings.CELERY_BEAT_SCHEDULE['athena-document-pass']['task'] == \
        'apps.ai_assistant.tasks.athena_document_pass_task'


def _infected(*args):
    return 'infected', ['Eicar-Test (FOUND)']


def test_clearing_scans_the_file_again_whatever_the_record_says(world, monkeypatch):
    """Review of 01df9c58, U1: the mark that the checks passed was taken at its word."""
    from apps.docs.services import document_sanitizer
    good, _, _ = world
    Contact.objects.create(email=ATHENA, role='agent', config={'agent': {'key': 'athena'}})
    monkeypatch.setattr(document_sanitizer, 'clamav_scan', _infected)
    out = athena_pass.run()
    assert out['cleared'] == [] and good.pk in [r['id'] for r in out['rejected']]
    good.refresh_from_db()
    assert not good.downloadable and good.path['storage'] == 'quarantine'


def test_a_file_no_check_can_run_on_stays_held_and_is_tried_again(tmp_path, world, monkeypatch):
    from apps.docs.services import document_sanitizer
    Contact.objects.create(email=ATHENA, role='agent', config={'agent': {'key': 'athena'}})
    text = _held(tmp_path, 'notes.txt', b'plain words', 'text/plain')
    monkeypatch.setattr(document_sanitizer, 'clamav_scan', lambda *a: ('not_run', ['virus scanner not reachable']))
    out = athena_pass.run()
    assert 'virus scanner not reachable' in {r['id']: r['why'] for r in out['left']}[text.pk]
    monkeypatch.setattr(document_sanitizer, 'clamav_scan', lambda *a: ('clean', []))
    assert text.pk in [r['id'] for r in athena_pass.run()['cleared']]


@pytest.mark.parametrize('where', ['data', 'outside', 'link'])
def test_only_a_file_in_the_quarantine_folder_is_released(tmp_path, world, monkeypatch, where):
    from apps.core.services.door import Refused
    from apps.docs.services import document_sanitizer
    from django.conf import settings
    settings.DATA_DIR = tmp_path / 'data'
    (tmp_path / 'data' / 'quarantine').mkdir(parents=True)
    target = tmp_path / 'data' / 'kept.txt' if where == 'data' else tmp_path / 'kept.txt'
    target.write_text('not an upload')
    key = {'data': 'kept.txt', 'outside': '../kept.txt', 'link': 'quarantine/l.txt'}[where]
    if where == 'link':
        (tmp_path / 'data' / 'quarantine' / 'l.txt').symlink_to(target)
    doc = Document.objects.create(name='x.txt', mime_type='text/plain', security_level=0,
                                  path={'storage': 'quarantine', 'key': key},
                                  config={'inline_content_b64': 'aGVsbG8=', 'inline_encoding': 'base64',
                                          'quarantine': {'status': 'sanitized', 'sanitized': True}})
    with pytest.raises(Refused):
        document_sanitizer.release(doc)
    Contact.objects.create(email=ATHENA, role='agent', config={'agent': {'key': 'athena'}})
    monkeypatch.setattr(document_sanitizer, 'clamav_scan', lambda *a: ('clean', []))
    assert doc.pk not in [r['id'] for r in athena_pass.run()['cleared']]
    doc.refresh_from_db()
    assert target.read_text() == 'not an upload' and not doc.downloadable
