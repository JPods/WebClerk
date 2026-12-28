"""The nightly export: no password hash or Connection credential in its readable files, and only the
server's own account can open them (D3-05)."""
import json
import os
import secrets
import stat

import pytest
from django.core.management import call_command

from apps.core.management.commands import export_data
from apps.core.services import secret_columns
from apps.sync.models import Connection

pytestmark = pytest.mark.django_db(databases='__all__')      # the export reads the side databases too


@pytest.fixture
def exported(tmp_path, settings, monkeypatch, django_user_model):
    # A model with no table (this one is registered for good once its test file is imported): its
    # failure is its own. In a whole-suite run it stopped every table after it from being written.
    import tests.test_base_model_pydantic  # noqa: F401
    # A model with no table (this one is registered for good once its test file is imported): its
    # failure is its own. In a whole-suite run it stopped every table after it from being written.
    import tests.test_base_model_pydantic  # noqa: F401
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


def test_no_token_or_session_table_is_written(exported):
    _root, day, *_ = exported
    written = {f.name for f in day.iterdir()}
    assert not written & {'session.json', 'outstandingtoken.json', 'blacklistedtoken.json'}
    assert 'contact.json' in written


def test_every_listed_column_exists_and_is_withheld():
    from django.apps import apps
    for name in secret_columns.COLUMNS:
        app_model, column = name.rsplit('.', 1)
        model = apps.get_model(app_model)
        assert column in secret_columns.withheld_columns(model), f'{name} is not a column'


def test_a_companys_tokens_and_password_are_not_exported():
    from apps.webserving.models import Company
    assert secret_columns.withheld_columns(Company) == {'athena_token', 'contact_password', 'email_verify_token'}


def test_every_column_named_like_a_secret_is_on_a_list():
    """Fails when a model gains one: put it in secret_columns.COLUMNS (withheld) or NOT_SECRET (exported)."""
    from django.apps import apps
    assert secret_columns.undecided(apps.get_models()) == []


def test_a_new_one_is_noticed():
    from django.apps.registry import Apps
    from django.db import models

    class Gadget(models.Model):
        partner_api_key = models.CharField(max_length=9)
        color = models.CharField(max_length=9)

        class Meta:
            app_label = 'core'
            apps = Apps()

    assert secret_columns.undecided([Gadget]) == ['core.Gadget.partner_api_key']


def test_the_lists_name_real_columns_and_cover_what_the_read_door_never_shows():
    from django.apps import apps
    from apps.core.services.field_leaves import NEVER_EXPOSED, resolve_model
    for name in secret_columns.TABLES:
        apps.get_model(name)
    for name in secret_columns.NOT_SECRET:
        app_model, column = name.rsplit('.', 1)
        apps.get_model(app_model)._meta.get_field(column)
    for name in NEVER_EXPOSED:
        key, field = name.rsplit('.', 1)
        assert field in secret_columns.withheld_columns(resolve_model(key)), name


def test_no_admin_function_serializes_a_model_whole():
    """af_export_records_to_json wrote any model as a fixture, password hashes and credentials
    included, past secret_columns. It had no route and no caller, so it is gone, not taught the list."""
    from apps.core import admin_functions
    assert admin_functions.get_function('af_export_records_to_json') is None
    assert not [f['name'] for f in admin_functions.list_functions() if 'export' in f['name']]
