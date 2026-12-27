"""HOLE: a role that edits documents could point one at any file under DATA_DIR and download it
(the lead, 2026-11-29).

The download resolved path.key to any file under DATA_DIR (backups, exports, snapshots, the
quarantine folder beside uploads), and `path` was editable through the door by any role whose edit
set reaches it. Now `path` is server-kept on document (only the upload and the sanitizer write it),
and the download serves only from the uploads/document root.
"""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.docs.models import Document

pytestmark = pytest.mark.django_db
SECRET = b'-- pg_dump of the whole company, passwords and all'


@pytest.fixture
def world(tmp_path, settings):
    settings.DATA_DIR = tmp_path
    (tmp_path / 'backups').mkdir()
    (tmp_path / 'backups' / 'wc_demo.sql').write_bytes(SECRET)
    (tmp_path / 'quarantine' / 'document').mkdir(parents=True)
    (tmp_path / 'quarantine' / 'document' / 'held.png').write_bytes(b'\x89PNG held, not cleared')
    (tmp_path / 'uploads' / 'document').mkdir(parents=True)
    (tmp_path / 'uploads' / 'document' / 'ok.txt').write_bytes(b'an ordinary served file')
    from tests.test_order_commands import _grant
    _grant('document', 'sales', {'view': ['id', 'name', 'path.key', 'path.storage'], 'edit': ['name', 'path.key', 'path.storage'], 'scope': {}})
    doc = Document.objects.create(name='legacy.txt', mime_type='text/plain', security_level=1,
                                  path={'storage': 'local', 'key': 'uploads/document/ok.txt'})
    sales = Contact.objects.create(email='path-sales@example.com', role='sales')
    client = APIClient()
    client.force_authenticate(user=sales)
    return client, doc


@pytest.mark.parametrize('key', ['backups/wc_demo.sql', 'quarantine/document/held.png'])
def test_a_save_cannot_point_a_document_at_another_file(world, key):
    client, doc = world
    response = client.put(f'/wcapi/document/{doc.pk}/', {'version': doc.version, 'path': {'storage': 'local', 'key': key}},
                          format='json')
    doc.refresh_from_db()
    assert doc.path['key'] == 'uploads/document/ok.txt'
    assert 'path' in str(response.content) and 'Not saved' in str(response.content)
    download = client.get(f'/wcapi/document/{doc.pk}/download/')
    body = b''.join(download.streaming_content) if hasattr(download, 'streaming_content') else download.content
    assert SECRET not in body and b'held, not cleared' not in body


@pytest.mark.parametrize('key', ['backups/wc_demo.sql', 'quarantine/document/held.png', 'exports/x.csv'])
def test_the_download_serves_only_from_the_uploads_root(world, key):
    _client, doc = world
    Document.objects.filter(pk=doc.pk).update(path={'storage': 'local', 'key': key})   # however it got there
    admin = APIClient()
    admin.force_authenticate(user=Contact.objects.create(email='path-admin@example.com', role='admin'))
    download = admin.get(f'/wcapi/document/{doc.pk}/download/')
    body = b''.join(download.streaming_content) if hasattr(download, 'streaming_content') else download.content
    assert download.status_code in (403, 404) and SECRET not in body


def test_an_ordinary_uploaded_file_still_serves(world):
    client, doc = world
    from tests.helpers.athena import athena_clears
    athena_clears()                         # no stamp, no file (Bill, 2026-11-29)
    download = client.get(f'/wcapi/document/{doc.pk}/download/')
    assert download.status_code == 200


def test_a_bundles_payload_path_is_server_kept():
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    from apps.sync.models import Bundle, Connection
    conn = Connection.objects.create(name='P', type='api', status='active')
    bundle = Bundle.objects.create(connection=conn, direction='push', model_name='item',
                                   config={'payload_path': 'bundles/push/item/1.json'})
    admin = Contact.objects.create(email='bundle-admin@example.com', role='admin')
    out = save_record(Actor(user=admin, kind='user'), {'config': {'payload_path': '../secrets.json'}},
                      model_key='sync_bundle', record_id=bundle.pk, expected_version=bundle.version)
    bundle.refresh_from_db()
    assert bundle.config['payload_path'] == 'bundles/push/item/1.json'
    # Said, in the message. The answer's record is projected as a read is (L9-001), and no role's
    # view list names config.payload_path, so the record no longer repeats it.
    assert any('Not saved: config' in m for m in out.messages)


@pytest.mark.parametrize('key, held', [('quarantine/document/held.png', True), ('quarantine/document', False),
                                       ('quarantine/document/gone.png', False)])
def test_what_is_held_in_quarantine_is_a_file(world, key, held):
    from apps.docs.views.upload_view import quarantined_file
    _client, doc = world
    doc.path = {'storage': 'quarantine', 'key': key}
    assert bool(quarantined_file(doc)) is held
