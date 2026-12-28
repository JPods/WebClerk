"""Athena's stamp: no stamp, no file; the bytes served are the bytes she cleared (Bill, 2026-11-29)."""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.docs.models import Document
from apps.docs.services import athena_pass, document_stamp
from apps.docs.views.upload_view import document_file

pytestmark = pytest.mark.django_db
ATHENA = 'athena@stamp-test.internal'


def _picture():
    from io import BytesIO
    from PIL import Image
    out = BytesIO()
    Image.new('RGB', (4, 4)).save(out, 'PNG')
    return out.getvalue()


#: As WebClerk stores it after the upload checks: re-encoded, so checking it again changes no byte.
PNG = _picture()


@pytest.fixture
def held(tmp_path, settings):
    settings.DATA_DIR = tmp_path
    settings.ATHENA_WC_EMAIL = ATHENA
    Contact.objects.create(email=ATHENA, role='agent', config={'agent': {'key': 'athena'}})
    path = tmp_path / 'quarantine' / 'a.png'
    path.parent.mkdir(parents=True)
    path.write_bytes(PNG)
    return Document.objects.create(name='a.png', mime_type='image/png', security_level=1,
                                   path={'storage': 'quarantine', 'key': 'quarantine/a.png'},
                                   config={'quarantine': {'status': 'sanitized', 'sanitized': True,
                                                          'athena_required': True, 'athena_cleared': False}})


def _admin():
    client = APIClient()
    client.force_authenticate(user=Contact.objects.create(email=f'adm{Contact.objects.count()}@example.com',
                                                          role='admin'))
    return client


def _download(doc):
    return _admin().get(f'/wcapi/document/{doc.pk}/download/')


def test_athena_stamps_what_she_clears_and_it_serves(held):
    athena_pass.run()
    held.refresh_from_db()
    stamp = held.config['quarantine']['stamp']
    assert (stamp['issuer'], stamp['alg'], stamp['document_id']) == ('athena', 'hmac-sha256', held.pk)
    assert stamp['sha256'] == document_stamp.stored_sha256(held)
    assert _download(held).status_code == 200


def test_a_file_swapped_after_clearance_is_not_served_and_goes_back_to_athena(held):
    athena_pass.run()
    held.refresh_from_db()
    with open(document_file(held), 'wb') as f:
        f.write(PNG + b'swapped')
    response = _download(held)
    assert response.status_code == 403 and 'not the one Athena cleared' in response.json()['message']
    held.refresh_from_db()
    assert held.review_state == 'waiting_for_review' and not held.downloadable
    athena_pass.run()                                   # her pass reviews the bytes now there, and stamps them
    held.refresh_from_db()
    assert _download(held).status_code == 200


def test_a_file_cleared_before_stamps_existed_is_held_until_the_pass_stamps_it(held):
    from apps.docs.services.document_sanitizer import athena_clear_document
    athena_clear_document(held, reviewer_id=1)          # cleared the old way, by a person: no stamp
    held.refresh_from_db()
    assert not held.downloadable and _download(held).status_code == 403
    out = athena_pass.run()
    assert [r['id'] for r in out['cleared']] == [held.pk]
    held.refresh_from_db()
    assert held.downloadable and _download(held).status_code == 200


def test_a_changed_key_voids_every_stamp_and_says_so(held, settings):
    athena_pass.run()
    held.refresh_from_db()
    settings.SECRET_KEY = settings.SECRET_KEY + '-rotated'
    response = _download(held)
    assert response.status_code == 403 and 'SECRET_KEY' in response.json()['message']
    data = _admin().post('/wcapi/_manage/', {'action': 'get_held_documents', 'params': {}}, format='json').json()['data']
    assert any('SECRET_KEY' in row['why'] for row in data['results'])


def test_a_stamp_from_wchq_is_not_accepted_yet(held):
    athena_pass.run()
    held.refresh_from_db()
    config = dict(held.config)
    config['quarantine'] = {**config['quarantine'], 'stamp': {**config['quarantine']['stamp'], 'issuer': 'wchq'}}
    Document.objects.filter(pk=held.pk).update(config=config)
    held.refresh_from_db()
    assert document_stamp.verify(held) == (False, 'issuer_wchq')
    assert 'issuer wchq is not accepted yet' in _download(held).json()['message']


def test_no_save_writes_a_stamp(held):
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    admin = Contact.objects.create(email='stamper@example.com', role='admin')
    forged = {'issuer': 'athena', 'alg': 'hmac-sha256', 'document_id': held.pk, 'sha256': 'x', 'sig': 'y'}
    save_record(Actor(user=admin, kind='user'), {'config.quarantine.stamp': forged}, model_key='document',
                record_id=held.pk, expected_version=held.version)
    held.refresh_from_db()
    assert 'stamp' not in held.config['quarantine']


# ── documents written before quarantine (the lead, 2026-11-29) ───────────

def test_a_text_record_has_no_file_and_is_not_held(held):
    doc = Document.objects.create(name='Help: invoices', security_level=1, body='How to invoice.',
                                  path={'heading': 'Invoices', 'git_path': 'readmes/invoices.md'})
    assert doc.review_state == 'no_file' and not doc.downloadable
    response = _download(doc)
    assert response.status_code == 404 and 'no file' in response.json()['message']
    out = athena_pass.run()
    assert doc.pk not in [r['id'] for r in out['cleared'] + out['rejected'] + out['left']]
    data = _admin().post('/wcapi/_manage/', {'action': 'get_held_documents', 'params': {}}, format='json').json()['data']
    assert doc.pk not in [r['id'] for r in data['results']]


def test_a_path_outside_webclerks_storage_is_a_link_never_served(held, tmp_path):
    (tmp_path / 'elsewhere').mkdir()
    (tmp_path / 'elsewhere' / 'plan.pdf').write_bytes(b'%PDF-1.4 someone else')
    doc = Document.objects.create(name='plan.pdf', mime_type='application/pdf', security_level=1,
                                  path={'storage': 'local', 'key': 'elsewhere/plan.pdf'})
    assert doc.review_state == 'link'
    response = _download(doc)
    assert response.status_code == 403 and "someone else's server" in response.json()['message']


def test_a_legacy_stored_file_is_checked_and_stamped_in_place_never_moved(held, tmp_path):
    (tmp_path / 'uploads' / 'document').mkdir(parents=True, exist_ok=True)
    import io
    from PIL import Image
    real = io.BytesIO()
    Image.new('RGB', (4, 4), 'green').save(real, format='PNG')
    (tmp_path / 'uploads' / 'document' / 'old.png').write_bytes(real.getvalue())
    doc = Document.objects.create(name='old.png', mime_type='image/png', security_level=1,
                                  path={'storage': 'local', 'key': 'uploads/document/old.png'})
    assert doc.review_state == 'waiting_for_review' and _download(doc).status_code == 403
    out = athena_pass.run(apply=False)
    assert any(r['id'] == doc.pk and 'in place' in r['why'] for r in out['left'])
    doc.refresh_from_db()
    assert 'quarantine' not in (doc.config or {})              # the report wrote nothing
    athena_pass.run()
    doc.refresh_from_db()
    assert doc.path['key'] == 'uploads/document/old.png'      # never moved
    assert doc.config['quarantine']['legacy'] is True and doc.config['quarantine']['stamp']
    assert _download(doc).status_code == 200


# ── every download counted, every refusal logged (Bill, 2026-11-29) ──────

def test_a_served_download_is_counted_and_logged_with_who(held):
    from apps.core.models.log import Log
    athena_pass.run()
    admin = Contact.objects.create(email='counter@example.com', role='admin')
    client = APIClient()
    client.force_authenticate(user=admin)
    assert client.get(f'/wcapi/document/{held.pk}/download/').status_code == 200
    held.refresh_from_db()
    assert held.count_accessed == 1 and held.metadata['history']['accessed']['contact_id'] == admin.pk
    entry = Log.objects.get(purpose='document-download', record_id=held.pk)
    assert entry.action == 'downloaded' and entry.config['details']['who'] == admin.pk


def test_a_refused_download_is_logged_with_the_reason_and_not_counted(held):
    from apps.core.models.log import Log
    assert _download(held).status_code == 403
    held.refresh_from_db()
    assert held.count_accessed == 0
    entry = Log.objects.get(purpose='document-download', record_id=held.pk)
    assert entry.action == 'refused' and entry.config['details']['code'] == 'document_held' and entry.config['details']['reason']


def test_no_save_writes_the_download_count(held):
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    admin = Contact.objects.create(email='count-saver@example.com', role='admin')
    save_record(Actor(user=admin, kind='user'), {'count_accessed': 999}, model_key='document',
                record_id=held.pk, expected_version=held.version)
    held.refresh_from_db()
    assert held.count_accessed == 0
