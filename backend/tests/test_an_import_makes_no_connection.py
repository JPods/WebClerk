"""An import makes no Connection and switches none on (Bill, 2026-12-26, Q688: an install loads the copy shipped
with its code; new definitions come only when an admin pulls them through a Connection).

Before: every import, the shipped file's and an upload's included, made wchq-conn-downstream active when it was
missing and was recorded as having come over it."""
import uuid

import pytest
import requests
from django.core.exceptions import ValidationError

from apps.core.models import Setting
from apps.core.services import bundle_import, installation_init, setting_bootstrap
from apps.sync.models import Bundle, Connection
from apps.sync.services import bundle_import as row_import
from tests.test_bundle_rows_are_held import _boss, _cmd

pytestmark = pytest.mark.django_db
HQ = 'wchq-conn-downstream'


@pytest.fixture(autouse=True)
def work_dir(tmp_path, settings):
    settings.WORK_DIR = tmp_path


def _row():
    return {'uuid': str(uuid.uuid4()), 'ida': f'zz-{uuid.uuid4().hex[:8]}', 'name': 'zz', 'purpose': 'wc:console',
            'config': {'zz': 1}}


def _import(row, **kw):
    result = bundle_import.run('settings', {'settings': [row]}, source='upload', load='settings', **kw)
    return Bundle.objects.get(pk=result['bundle_id'])


def test_an_upload_and_a_rerun_make_no_connection_and_name_none():
    Connection.objects.filter(ida=HQ).delete()
    before = Connection.objects.count()
    record = _import(_row())
    assert record.connection_id is None and record.status == 'complete' and 'none' in str(record)
    bundle_import.rerun(record.pk)
    assert Connection.objects.count() == before


def test_the_shipped_set_the_server_loads_itself_names_none(monkeypatch):
    from apps.core.services import bundle_catalogue
    Connection.objects.filter(ida=HQ).delete()
    monkeypatch.setitem(bundle_catalogue.DEFINITION_BUNDLES, 'zz_kind', ('settings', lambda: False))
    monkeypatch.setattr(installation_init, 'load_from_disk', lambda *a, **k: ({'settings': [_row()]}, ''))
    installation_init.reset_asked('zz_kind')
    installation_init.ensure_defined('zz_kind')
    assert Bundle.objects.filter(purpose=bundle_import.PURPOSE).latest('pk').connection_id is None
    assert not Connection.objects.filter(ida=HQ).exists()


class _Answer:
    def __init__(self, body, status=200):
        self.status_code, self.body, self.raw = status, body, self

    def read(self, n, decode_content=True):
        return self.body[:n]


def _pull(monkeypatch, answer):
    asked = {}
    monkeypatch.setattr(requests, 'get', lambda url, **kw: asked.update(url=url, **kw) or answer)
    return setting_bootstrap.fetch_from_wchq('zz-not-a-token'), asked


def _wc_hq(**kw):
    Connection.objects.filter(ida=HQ).delete()
    return Connection.objects.create(**{'ida': HQ, 'name': 'WC_HQ', 'type': 'api', 'status': 'active', **kw})


def test_an_admins_pull_comes_over_the_wc_hq_connection(monkeypatch):
    import json
    conn, row = _wc_hq(), _row()
    result, _asked = _pull(monkeypatch, _Answer(json.dumps({'settings': [row]}).encode()))
    assert result['success'] and Setting.objects.filter(uuid=row['uuid']).exists(), result
    assert Bundle.objects.get(pk=result['bundle_id']).connection_id == conn.pk


@pytest.mark.parametrize('case, said', [
    ('missing', 'seed_connections'), ('paused', 'paused'), ('not in use', 'active'), ('another database', 'belongs to database')])
def test_a_pull_is_refused_before_wc_hq_is_asked_without_its_connection(monkeypatch, case, said):
    """Q688, "through a Connection". Until the read of fix/w15 the pull went ahead with it paused or missing, and
    this file said so; the switch is the owner's, so it is honoured, and the pull neither makes it nor turns it on."""
    import json
    conn = _wc_hq(**({'status': 'paused'} if case == 'paused' else {'is_active': False} if case == 'not in use' else {}))
    if case == 'missing':
        conn.delete()
    if case == 'another database':
        Connection.objects.filter(pk=conn.pk).update(owned_by='zz-elsewhere')
    before = list(Connection.objects.order_by('pk').values_list('pk', 'status', 'is_active', 'owned_by'))
    row, bundles = _row(), Bundle.objects.count()

    result, asked = _pull(monkeypatch, _Answer(json.dumps({'settings': [row]}).encode()))

    assert not result['success'] and said in result['errors'][0] and not asked, (result, asked)
    assert not Setting.objects.filter(uuid=row['uuid']).exists() and Bundle.objects.count() == bundles
    assert list(Connection.objects.order_by('pk').values_list('pk', 'status', 'is_active', 'owned_by')) == before


def test_a_pull_follows_no_redirect_and_takes_no_more_than_a_bundle(monkeypatch):
    _wc_hq()
    monkeypatch.setattr(installation_init, 'LARGEST_BUNDLE', 64)
    result, asked = _pull(monkeypatch, _Answer(b'x' * 65))
    assert not result['success'] and 'more than' in result['errors'][0]
    assert asked['allow_redirects'] is False and asked['url'].startswith('https://webclerk.com/')
    assert not _pull(monkeypatch, _Answer(b'', 302))[0]['success']


def test_only_that_record_has_no_connection():
    with pytest.raises(ValidationError, match='goes over a Connection'):
        Bundle.objects.create(direction='pull', model_name='item')
    with pytest.raises(ValidationError, match='goes over a Connection'):
        Bundle.objects.create(direction='push', model_name='item', purpose=bundle_import.PURPOSE)
    record = _import(_row())
    record.connection = Connection.objects.create(name='zz', type='api')
    with pytest.raises(ValidationError, match='kept once a bundle is stored'):
        record.save()


def test_its_file_is_not_taken_in_by_the_row_import(client, django_user_model):
    """Which way it went and what it came over still decide: received over nothing, it is held to no role."""
    record = _import(_row())
    record.save_payload_to_disk({'records': [{'model_name': 'item', 'uuid': str(uuid.uuid4()), 'name': 'zz'}]})
    _boss(client, django_user_model)
    for verb in ('preview', 'import'):
        status, _, body = _cmd(client, record, verb)
        assert status == 409 and body['error']['code'] == 'outside_connection', body
        assert 'came over no Connection' in body['message']
    with pytest.raises(row_import.Refused):
        row_import._records(record)
