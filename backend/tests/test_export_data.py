"""The nightly export: no password hash or Connection credential in its readable files, and only the
server's own account can open them (D3-05)."""
import json
import os
import secrets
import stat

import pytest
from django.core.management import call_command

from apps.core.management.commands import export_data
from apps.sync.models import Connection

pytestmark = pytest.mark.django_db


@pytest.fixture
def exported(tmp_path, settings, monkeypatch, django_user_model):
    monkeypatch.setattr(export_data.Command, '_pg_dump', lambda self, target_dir: None)
    settings.DATA_DIR = tmp_path
    root = tmp_path / 'exports'
    root.mkdir(mode=0o755)                    # as an installation made before the rule has it
    root.chmod(0o755)
    person = django_user_model.objects.create_user(email='pat@example.fake', password='x', username='', role='admin')
    conn = Connection(name='Partner', type='api', status='active', config={'endpoint': 'https://p.example.test/'})
    key = secrets.token_urlsafe(24)
    conn.set_sync_key(key)
    conn.save()
    umask = os.umask(0o022)
    os.umask(umask)
    call_command('export_data')
    after = os.umask(umask)
    assert after == umask, 'the command puts the umask back'
    [day] = root.iterdir()
    return root, day, person, conn, key


def test_no_file_holds_a_hash_or_a_credential(exported):
    _root, day, person, conn, key = exported
    files = {f.name: f.read_text() for f in day.iterdir()}
    for name, text in files.items():
        assert person.password not in text, f'a password hash is in {name}'
        assert key not in text, f'a Connection key is in {name}'
    [row] = [r for r in json.loads(files['connection.json']) if r['pk'] == conn.pk]
    assert 'encryption' not in row['fields']
    assert row['fields']['name'] == 'Partner' and row['fields']['config']['endpoint'], 'the rest is exported'
    [who] = [r for r in json.loads(files['contact.json']) if r['pk'] == person.pk]
    assert 'password' not in who['fields'] and who['fields']['email'] == 'pat@example.fake'


def test_only_the_servers_account_can_open_it(exported):
    root, day, *_ = exported
    assert stat.S_IMODE(root.stat().st_mode) == 0o700 and stat.S_IMODE(day.stat().st_mode) == 0o700
    assert {stat.S_IMODE(f.stat().st_mode) for f in day.iterdir()} == {0o600}
