"""Loading the shipped set, or any file, into an installation in use (review of 2026-12-26, 1, 2, 3 and 5).

A refused set is an error and leaves nothing half in; what the company took away or switched off stays so;
and a record number is not a name."""
import copy
import io
import json
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.accounts.models import Currency
from apps.core.models import Contact, Report, Setting
from apps.core.services.package_manifest import stamp
from apps.core.services.record_import import import_records

BACKEND = Path(__file__).resolve().parents[1]
FILES = ('init-bundle.json', 'settings-bundle.json', 'demo-bundle.json')


def _shipped():
    return json.loads((BACKEND / 'init-bundle.json').read_text())


def _file(tmp_path, bundle):
    path = tmp_path / 'set.json'
    path.write_text(json.dumps(bundle))
    stamp(path, commit='')
    return str(path)


@pytest.fixture
def in_use(db):
    """Somebody works here: what is switched off, hidden or allowed is their decision."""
    return Contact.objects.create(email='someone@used.fake')


# ── 1: a refused set is an error ─────────────────────────────────────────────────────────────

@pytest.mark.django_db
def test_a_set_with_one_refused_report_stops_the_command_and_leaves_nothing(tmp_path):
    shipped = _shipped()
    good = shipped['reports'][:2]
    bad = {**copy.deepcopy(good[0]), 'uuid': '00000000-0000-4000-8000-0000000000aa', 'ida': 'bad', 'name': 'Bad',
           'security_level': 984}
    path = _file(tmp_path, {'currencies': shipped['currencies'], 'reports': [*good, bad]})
    said = io.StringIO()
    with pytest.raises(CommandError, match='Nothing of this file was loaded'):
        call_command('unpack_init_bundle', input=path, stdout=said)
    assert 'is no level' in said.getvalue()
    assert not Report.objects.filter(uuid__in=[r['uuid'] for r in good]).exists()
    assert not Currency.objects.filter(code='THB').exists()          # the parts before it are out too


@pytest.mark.django_db
def test_a_file_with_no_records_is_an_error(tmp_path):
    with pytest.raises(CommandError):
        path = tmp_path / 'empty.json'
        path.write_text('{"settings": []}')
        stamp(path, commit='')
        call_command('unpack_init_bundle', input=str(path), stdout=io.StringIO())


# ── 2: what the company took away stays away ─────────────────────────────────────────────────

@pytest.mark.django_db
@pytest.mark.parametrize('replace', [False, True])
def test_a_role_the_company_removed_does_not_come_back(in_use, replace):
    row = next(s for s in _shipped()['settings'] if s['purpose'] == 'wc:model' and s['parent_model'] == 'order')
    here = Setting.objects.filter(purpose='wc:model', parent_model='order', is_active=True).first() \
        or Setting.authorized_create(ida=row['ida'], purpose='wc:model', parent_model='order', name=row['name'],
                                     scope='system')
    access = copy.deepcopy(row['config']['access'])
    del access['roles']['rep']
    access['roles']['sales'].update(view=[], edit=[])
    here.config = {'access': access}
    here.save()
    done = import_records('core.Setting', [row], match_on=('uuid',), authoritative=True, replace=replace)
    assert done['errors'] == []
    here.refresh_from_db()
    assert here.config['access'] == access
    assert here.config['layout'] == row['config']['layout']          # the rest of the definition arrives


@pytest.mark.django_db
@pytest.mark.parametrize('purpose', ['wc:security'])
def test_a_security_setting_here_is_left_as_it_is(in_use, purpose):
    row = next(s for s in _shipped()['settings'] if s['purpose'] == purpose)
    Setting.objects.filter(purpose=purpose).delete()
    here = Setting.authorized_create(ida=row['ida'], purpose=purpose, name=row['name'], scope='system',
                                     config={'ours': True})
    done = import_records('core.Setting', [row], match_on=('uuid',), authoritative=True)
    assert done['errors'] == []
    here.refresh_from_db()
    assert here.config == {'ours': True}


@pytest.mark.django_db
def test_a_new_installation_ends_with_the_access_that_ships():
    """The seeds write a bare definition first (admin, agent, superuser): the shipped set completes it."""
    Setting.objects.filter(purpose__in=('wc:model', 'wc:company_profile')).delete()     # conftest's own
    call_command('seed_freshstart', stdout=io.StringIO())
    seeded = {s.parent_model: set(((s.config or {}).get('access') or {}).get('roles') or {})
              for s in Setting.objects.filter(purpose='wc:model')}
    call_command('unpack_init_bundle', stdout=io.StringIO())
    wrong = []
    for row in _shipped()['settings']:
        if row['purpose'] != 'wc:model':
            continue
        want = (row['config'].get('access') or {}).get('roles') or {}
        here = Setting.objects.get(purpose='wc:model', parent_model=row['parent_model'], is_active=True)
        got = (here.config.get('access') or {}).get('roles') or {}
        wrong += [(row['parent_model'], role) for role in want
                  if role not in got or (role not in seeded.get(row['parent_model'], ()) and got[role] != want[role])]
    assert wrong == []


# ── 3: what the company switched off or hid stays so ─────────────────────────────────────────

@pytest.mark.django_db
def test_what_is_switched_off_or_hidden_stays_so_and_zero_is_a_value(in_use):
    rows = [r for r in _shipped()['currencies'] if r['code'] in ('THB', 'EUR', 'USD')]
    assert all(r['is_active'] is True and r['security_level'] == 1 for r in rows)
    import_records('accounts.Currency', rows, match_on=('code',), authoritative=True)
    Currency.objects.filter(code='THB').update(is_active=False)
    Currency.objects.filter(code='EUR').update(security_level=0)
    Currency.objects.filter(code='USD').update(precision=0, symbol='')
    import_records('accounts.Currency', rows, match_on=('code',), authoritative=True)
    assert Currency.objects.get(code='THB').is_active is False
    assert Currency.objects.get(code='EUR').security_level == 0
    dollar = Currency.objects.get(code='USD')
    assert (dollar.precision, dollar.symbol) == (0, '$')              # 0 is a figure; '' is nothing


@pytest.mark.django_db
def test_replacing_a_definition_switches_nothing_on(in_use):
    row = {'uuid': '00000000-0000-4000-8000-0000000000bb', 'ida': 'zz', 'name': 'zz', 'purpose': 'wc:zz_test',
           'scope': 'system', 'config': {'a': 1}, 'is_active': True, 'security_level': 1}
    here = Setting.authorized_create(uuid=row['uuid'], ida='zz', name='zz', purpose='wc:zz_test', scope='system',
                                     is_active=False)
    Setting.objects.filter(pk=here.pk).update(security_level=0)
    for replace in (False, True):
        import_records('core.Setting', [row], match_on=('uuid',), authoritative=True, replace=replace)
        here.refresh_from_db()
        assert (here.is_active, here.security_level, here.config) == (False, 0, {'a': 1})


# ── 5: a record number is not a name ─────────────────────────────────────────────────────────

@pytest.mark.django_db
def test_two_settings_that_share_only_a_number_are_two():
    ours = Setting.authorized_create(ida='45', purpose='wc:zz_test', name='ours', scope='system', config={'ours': 1})
    row = {'uuid': '00000000-0000-4000-8000-0000000000cc', 'ida': '45', 'purpose': 'wc:zz_test', 'name': 'theirs',
           'scope': 'system', 'config': {'theirs': 1}}
    done = import_records('core.Setting', [row], match_on=('uuid',), authoritative=True)
    assert (done['created'], done['errors']) == (1, [])
    ours.refresh_from_db()
    assert ours.config == {'ours': 1}


@pytest.mark.parametrize('name', FILES)
def test_no_shipped_setting_is_named_by_a_number(name):
    rows = json.loads((BACKEND / name).read_text())['settings']
    assert [(r['purpose'], r['ida'], r['name']) for r in rows if str(r.get('ida') or '').isdigit()] == []
