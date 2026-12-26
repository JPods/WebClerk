"""What a Setting or a Report from a file may hold (bundle door review B9, B10; one rule for every
importer: bundle_authority.refuse_authority).

- A file brings no role access, hook points or hooks but exactly the shipped ones.
- The settings upload is a superuser's, as writing a Setting is, and loads the whole file or nothing.
- The server fetches nothing from WC_HQ on its own, and a fetch a person asks for goes to WC_HQ only.
"""
import json
import uuid

import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact, Setting
from apps.core.services import bundle_authority, bundle_import, installation_init
from apps.core.services.bundle_authority import AuthorityRefused, refuse_authority
from apps.sync.models.bundle import Bundle

pytestmark = pytest.mark.django_db
GRANT = {'roles': {'support': {'view': ['id'], 'edit': ['id'], 'delete': True}}}


def _client(role, **extra):
    user = Contact.objects.create(email=f'{role}-{Contact.objects.count()}@example.com', role=role, **extra)
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _plain(**kw):
    return {'uuid': str(uuid.uuid4()), 'ida': f'zz-{uuid.uuid4().hex[:8]}', 'name': 'zz plain', 'purpose': 'wc:console',
            'config': {'zz_note': 1}, **kw}


def _shipped_definition():
    rows = json.loads((bundle_authority.BACKEND / 'init-bundle.json').read_text())['settings']
    return next(r for r in rows if r.get('purpose') == 'wc:model' and (r.get('config') or {}).get('access'))


def _item_roles():
    return Setting.objects.get(purpose='wc:model', parent_model='item', is_active=True).config['access']['roles']


# ── the rule ────────────────────────────────────────────────────────────

def test_a_setting_with_no_authority_passes():
    refuse_authority(settings=[_plain(), _plain(purpose='wc:model', parent_model='item', config={'layout': {}})])


def test_role_access_from_a_file_is_refused_by_name():
    row = _plain(purpose='wc:model', parent_model='item', ida='wc-model-item', config={'access': GRANT})
    with pytest.raises(AuthorityRefused) as refused:
        refuse_authority(settings=[_plain(), row])
    assert len(refused.value.wrong) == 1
    assert 'wc-model-item' in refused.value.wrong[0] and 'config.access' in refused.value.wrong[0]


@pytest.mark.parametrize('purpose', bundle_authority.AUTHORITY_PURPOSES)
def test_hook_points_and_security_settings_from_a_file_are_refused(purpose):
    with pytest.raises(AuthorityRefused):
        refuse_authority(settings=[_plain(purpose=purpose, config={'points': {'zz.point': {}}})])


def test_a_report_with_hooks_from_a_file_is_refused():
    with pytest.raises(AuthorityRefused, match='config.hooks'):
        refuse_authority(reports=[{'uuid': str(uuid.uuid4()), 'name': 'zz', 'config': {'hooks': {'points': {'zz': []}}}}])
    refuse_authority(reports=[{'uuid': str(uuid.uuid4()), 'name': 'zz', 'config': {'form': {}}}])


def test_exactly_what_a_shipped_file_carries_passes_and_one_more_right_does_not():
    shipped = _shipped_definition()
    refuse_authority(settings=[shipped])
    refuse_authority(settings=[{**shipped, 'uuid': str(uuid.uuid4())}])        # known by its model, as it is loaded
    widened = json.loads(json.dumps(shipped))
    widened['config']['access'].setdefault('roles', {})['support'] = GRANT['roles']['support']
    with pytest.raises(AuthorityRefused):
        refuse_authority(settings=[widened])


def test_every_shipped_bundle_passes_whole():
    for name in bundle_authority.SHIPPED:
        bundle = json.loads((bundle_authority.BACKEND / name).read_text())
        bundle_authority.refuse_authority_in({'settings': bundle.get('settings') or [], 'reports': bundle.get('reports') or []})


# ── the importer every bundle goes through ──────────────────────────────

def test_the_importer_refuses_authority_and_keeps_the_record_of_it(tmp_path, settings):
    settings.WORK_DIR = tmp_path
    row = _plain(purpose='wc:model', parent_model='item', config={'access': GRANT})
    with pytest.raises(AuthorityRefused):
        bundle_import.run('settings', {'settings': [_plain(), row]}, source='test', load='settings')
    assert 'support' not in _item_roles()
    record = Bundle.objects.filter(purpose=bundle_import.PURPOSE).latest('pk')
    assert record.status == 'defects' and 'config.access' in str(record.response['defects'])


def test_a_setting_is_judged_by_what_it_is_here_not_by_the_files_word():
    """Review of fix/w13, P2: a row with the uuid of an authority Setting and no purpose passed."""
    here = Setting(ida='zz-hook-points', name='zz hook points', purpose='wc:hook_points', config={'points': {}})
    here._setting_create_authorized = True
    here.save()
    for said in ({}, {'purpose': 'wc:console'}):
        row = {'uuid': str(here.uuid), 'ida': 'zz-hook-points', 'name': 'zz', 'config': {'points': {'zz~save_pre': {}}}, **said}
        with pytest.raises(AuthorityRefused) as refused:
            refuse_authority(settings=[_plain(), row])
        assert len(refused.value.wrong) == 1 and 'wc:hook_points Setting here' in refused.value.wrong[0]
    with pytest.raises(AuthorityRefused):                                 # and with the right purpose, as before
        refuse_authority(settings=[{'uuid': str(here.uuid), 'purpose': 'wc:hook_points', 'config': {'points': {'zz': {}}}}])
    refuse_authority(settings=[{'uuid': 'zz-not-a-uuid', 'purpose': 'wc:console', 'config': {'zz': 1}}])


def _access_as_shipped(model):
    rows = json.loads((bundle_authority.BACKEND / 'init-bundle.json').read_text())['settings']
    row = next(r for r in rows if r.get('purpose') == 'wc:model' and r.get('parent_model') == model)
    assert '@all' in json.dumps(row['config']['access']), 'the case is a list that fits any model'
    return row


@pytest.mark.parametrize('target', ['invoice', 'connection'])
def test_one_models_shipped_access_does_not_land_on_another_models_setting(target, tmp_path, settings):
    """Final read of fix/w13, F1: the loader finds the Setting by uuid, whatever model the row names."""
    settings.WORK_DIR = tmp_path
    item = _access_as_shipped('item')
    stored = Setting.objects.get(purpose='wc:model', parent_model=target, is_active=True)
    before = json.dumps(stored.config, sort_keys=True)
    row = {**item, 'uuid': str(stored.uuid)}
    with pytest.raises(AuthorityRefused) as refused:
        refuse_authority(settings=[_plain(), row])
    assert len(refused.value.wrong) == 1
    assert f'the {target} Setting here' in refused.value.wrong[0] and 'for item' in refused.value.wrong[0]

    with pytest.raises(AuthorityRefused):
        bundle_import.run('settings', {'settings': [row]}, source='test', load='settings')
    stored.refresh_from_db()
    assert json.dumps(stored.config, sort_keys=True) == before


@pytest.mark.parametrize('here', [True, False])
def test_a_shipped_uuid_does_not_carry_its_access_to_another_models_name(here):
    """The second form: item's shipped uuid and access, on a row that says connection."""
    item = _access_as_shipped('item')
    Setting.objects.filter(purpose='wc:model', parent_model='item').update(
        uuid=item['uuid'] if here else uuid.uuid4())
    for said in ('connection', None, ''):
        with pytest.raises(AuthorityRefused):
            refuse_authority(settings=[{**item, 'parent_model': said}])
    refuse_authority(settings=[item])


def test_a_setting_without_access_may_write_no_model_its_own_way():
    """The company profile is written with None, '' or 'setting' for its model; it still merges."""
    profile = _plain(purpose='wc:company_profile')
    here = Setting(uuid=profile['uuid'], ida=profile['ida'], name='zz', purpose='wc:company_profile', config={})
    here._setting_create_authorized = True
    here.save()
    for said in (None, '', 'setting'):
        refuse_authority(settings=[{**profile, 'parent_model': said}])


def test_the_operators_own_file_at_the_shell_restores_access(tmp_path, settings):
    settings.WORK_DIR = tmp_path
    row = _plain(purpose='wc:model', parent_model='item', config={'access': GRANT})
    try:
        result = bundle_import.run('settings', {'settings': [row]}, source='test', load='settings', operators_own=True)
        assert result['errors'] == [] and _item_roles()['support'] == GRANT['roles']['support']
    finally:
        from apps.core.services import access
        access.clear_cache()


# ── the upload ──────────────────────────────────────────────────────────

def test_an_admin_does_not_upload_settings(tmp_path, settings):
    settings.WORK_DIR = tmp_path
    row = _plain()
    response = _client('admin').post('/wcapi/_settings_bootstrap/', {'settings': [row]}, format='json')
    assert response.status_code == 403, response.content
    assert not Setting.objects.filter(uuid=row['uuid']).exists()
    assert _client('admin').post('/wcapi/_settings_fetch_hq/', {'athena_token': 'zz'}, format='json').status_code == 403


def test_a_superusers_upload_is_whole_or_nothing(tmp_path, settings):
    settings.WORK_DIR = tmp_path
    good = _plain()
    boss = _client('admin', is_superuser=True)
    response = boss.post('/wcapi/_settings_bootstrap/', {'settings': [good, 'not a record']}, format='json')
    assert response.status_code == 422, response.content
    body = response.json()
    assert body['data']['created'] == 0 and 'Nothing of this file was loaded' in str(body['error'])
    assert not Setting.objects.filter(uuid=good['uuid']).exists()

    response = boss.post('/wcapi/_settings_bootstrap/', {'settings': [good]}, format='json')
    assert response.status_code == 200, response.content
    assert Setting.objects.filter(uuid=good['uuid']).exists()


def test_a_superusers_upload_brings_no_role_access(tmp_path, settings):
    settings.WORK_DIR = tmp_path
    good = _plain()
    row = _plain(purpose='wc:model', parent_model='item', config={'access': GRANT})
    response = _client('admin', is_superuser=True).post('/wcapi/_settings_bootstrap/', {'settings': [good, row]}, format='json')
    assert response.status_code == 422 and 'config.access' in str(response.json()['error'])
    assert not Setting.objects.filter(uuid=good['uuid']).exists() and 'support' not in _item_roles()


# ── WC_HQ ───────────────────────────────────────────────────────────────

def test_the_running_server_asks_nobody(monkeypatch):
    from apps.core.services import bundle_catalogue
    monkeypatch.setitem(bundle_catalogue.DEFINITION_BUNDLES, 'zz_kind', ('settings', lambda: False))
    monkeypatch.setattr(installation_init, 'fetch_from_hq', lambda *a, **k: pytest.fail('WC_HQ was asked'))
    monkeypatch.setattr(installation_init, 'load_from_disk', lambda *a, **k: (None, 'no shipped bundle'))
    installation_init.reset_asked('zz_kind')
    assert installation_init.ensure_defined('zz_kind') is False


def test_a_missing_role_map_brings_the_company_profile_and_no_role_access():
    bundle, source, err = installation_init.get_bundle('gls', offline=True)
    assert source == 'disk' and not err
    assert {s['purpose'] for s in bundle['settings']} == {'wc:company_profile'}
    assert not any(bundle_authority.setting_authority(s) for s in bundle['settings'])


@pytest.mark.parametrize('endpoint, says', [('http://webclerk.com', 'https only'),
                                            ('https://elsewhere.invalid', 'is not WC_HQ')])
def test_a_fetch_goes_to_wc_hq_over_https_only(monkeypatch, endpoint, says):
    from apps.core.services import alice_connections
    monkeypatch.setattr(alice_connections, '_hq_base_url', lambda: 'https://webclerk.com')
    monkeypatch.setattr(alice_connections, 'bundle_url', lambda name: (endpoint + '/wcapi/get/bundle_init.json', ''))
    monkeypatch.setattr(installation_init.urllib.request, 'build_opener',
                        lambda *a, **k: pytest.fail('a request was made'))
    bundle, err = installation_init.fetch_from_hq('init')
    assert bundle is None and says in err


def test_a_redirect_is_not_followed():
    import urllib.error
    with pytest.raises(urllib.error.URLError, match='not followed'):
        installation_init._NoRedirect().redirect_request(None, None, 302, 'Found', {}, 'https://elsewhere.invalid/')


def test_an_answer_larger_than_a_bundle_is_not_loaded(monkeypatch):
    class Answer:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self, n): return b'x' * n

    class Opener:
        def open(self, req, timeout=None): return Answer()

    monkeypatch.setattr(installation_init, 'LARGEST_BUNDLE', 1024)
    monkeypatch.setattr(installation_init.urllib.request, 'build_opener', lambda *a, **k: Opener())
    bundle, err = installation_init.fetch_from_hq('init', url='https://webclerk.com/wcapi/get/bundle_init.json')
    assert bundle is None and 'more than' in err
