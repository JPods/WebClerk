"""What an upload, a partner's bundle and a review note write goes through save_record (R-005, R-012,
R-013): the record's version, hooks and history are kept as for any other save."""
import pytest
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.sync.models import Bundle, Connection
from apps.transactions.models import Purchase

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _fresh_counts():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def saves(monkeypatch):
    """Which models save_record wrote, and as whom, by every route's own name for it."""
    from apps.core.services import save
    seen, real = [], save.save_record

    def counted(actor, data, *, model_key=None, **more):
        seen.append((actor.kind, model_key))
        return real(actor, data, model_key=model_key, **more)
    monkeypatch.setattr(save, 'save_record', counted)
    for module in ('apps.core.views.setting_parade', 'apps.sync.services.bundle_record'):
        monkeypatch.setattr(f'{module}.save_record', counted)
    return seen


def test_an_upload_makes_its_document_at_the_door(saves, settings, tmp_path):
    from apps.docs.models import Document
    settings.DATA_DIR = str(tmp_path)
    person = Contact.objects.create(email='upload-door@example.com', role='admin')
    client = APIClient()
    client.force_authenticate(user=person)
    answer = client.post('/wcapi/upload/', {'file': SimpleUploadedFile('note.txt', b'hello', 'text/plain')})
    assert answer.status_code == 201, answer.content
    doc = Document.objects.get(pk=answer.json().get('document_id') or answer.json()['data']['document_id'])
    assert saves == [('system', 'document')] * 2
    assert doc.path['storage'] == 'quarantine' and doc.path['url'] == f'/wcapi/document/{doc.pk}/'
    assert doc.config['upload']['contact_id'] == person.pk and doc.config['quarantine']['uploaded_by'] == person.pk
    assert not doc.downloadable


def test_an_upload_the_door_refuses_says_why_and_keeps_no_file(settings, tmp_path):
    from apps.docs.models import Document
    settings.DATA_DIR = str(tmp_path)
    client = APIClient()
    client.force_authenticate(user=Contact.objects.create(email='upload-long@example.com', role='admin'))
    answer = client.post('/wcapi/upload/', {'file': SimpleUploadedFile('note.txt', b'hello', 'text/plain'), 'purpose': 'p' * 400})
    assert answer.status_code == 400 and 'purpose' in answer.content.decode(), answer.content
    assert not Document.objects.exists() and not [f for f in tmp_path.rglob('*') if f.is_file()]


def test_a_purchase_lists_the_bundle_it_was_sent_in_at_the_door(saves):
    from apps.sync.services import bundle_record
    po = Purchase.objects.create(ida='PO-DOOR', refs={'tags': ['kept'], 'links': {'bundle': [{'bundle_uuid': 'one'}]}})
    before = po.version
    bundle_record.add_to_purchase(po, {'bundle_uuid': 'two', 'status': 'queued'})
    po.refresh_from_db()
    assert [b['bundle_uuid'] for b in po.refs['links']['bundle']] == ['one', 'two']
    assert po.refs['tags'] == ['kept'] and po.version > before and saves == [('system', 'purchase')]


def test_a_bundle_is_recorded_and_noted_at_the_door(saves):
    from apps.sync.services import bundle_record
    conn = Connection.objects.create(name='Partner door', type='api', status='active')
    bundle = bundle_record.make({'rows': [1]}, connection=conn, direction='pull', model_name='order', status='',
                                config={'bundle_uuid': 'u-1'})
    bundle_record.note(bundle, status='success', response={'ack': True}, dt_processed=5)
    held = Bundle.objects.get(pk=bundle.pk)
    assert (held.connection_id, held.status, held.response, held.dt_processed) == (conn.pk, 'success', {'ack': True}, 5)
    assert held.config['bundle_uuid'] == 'u-1' and held.get_payload() == {'rows': [1]}
    assert saves == [('system', 'bundle')] * 2


def test_a_partners_words_that_fit_no_field_are_refused_and_said():
    """The door checks them, so what a sender got wrong is a 400 with why, not a stored row."""
    from tests.test_received_bundles_wait import KEY
    conn = Connection.objects.create(name='Partner door', type='api', status='active')
    conn.set_sync_key(KEY)
    conn.save()
    answer = APIClient().post('/wcapi/sync/receive/', {'sequence': 'third', 'payload': {'type': 'note'}},
                              format='json', HTTP_X_SYNC_KEY=KEY)
    assert answer.status_code == 400 and 'sequence' in answer.content.decode()
    assert not Bundle.objects.filter(connection=conn).exists()


def test_a_review_note_on_a_setting_is_a_save_like_any_other(saves):
    from apps.core.models import Setting
    setting = Setting.authorized_create(ida='zz-door-note', name='zz Door note', purpose='zz:test', security_level=1, config={})
    before = setting.version
    client = APIClient()
    client.force_authenticate(user=Contact.objects.create(email='note-door@example.com', role='sales'))
    answer = client.post('/wcapi/_setting_parade_feedback/',
                         {'setting_id': setting.pk, 'feedback': 'understood', 'reviewed_by': 'someone else'}, format='json')
    assert answer.status_code == 200, answer.content
    setting.refresh_from_db()
    assert setting.prefs['parade_feedback']['reviewed_by'] == 'note-door@example.com'
    assert setting.version > before and saves == [('system', 'setting')]
