"""S2-001, remainder: a customer or buyer does not read a login's authority flags or the company's backup
on their own contact, nor a vendor a project's budget and notes. Staff read them as before."""
import importlib
import json
import secrets
from pathlib import Path

import pytest
from django.test import Client

from apps.core.models import Contact, Setting
from apps.core.services import access
from tests.utils import sign_in

MIGRATION = importlib.import_module('apps.core.migrations.0122_internal_leaves_stay_inside')
BACKEND = Path(__file__).resolve().parents[1]
BUNDLES = ('init-bundle.json', 'settings-bundle.json', 'demo-bundle.json', '../settings-bundle.json')
FLAGS = ('role', 'is_staff', 'is_superuser', 'security_level', 'last_login', 'config.backup.email')


def _held(name):
    return {s['parent_model']: s['config']['access'] for s in json.loads((BACKEND / name).read_text())['settings']
            if s.get('purpose') == 'wc:model' and s.get('parent_model') in MIGRATION.INTERNAL
            and isinstance((s.get('config') or {}).get('access'), dict)}


def _reads(acc, role):
    paths = (acc['roles'].get(role) or {}).get('view')
    return access.expand_sets(paths, acc.get('sets') or {}) if isinstance(paths, list) else []


@pytest.mark.parametrize('name', BUNDLES)
def test_no_shipped_outside_role_reads_an_internal_leaf_and_staff_still_do(name):
    held = _held(name)
    assert set(held) == {'contact', 'project'}
    for model, acc in held.items():
        for role in MIGRATION.OUTSIDE:
            assert not [p for p in _reads(acc, role) if MIGRATION.is_internal(model, p)], (model, role)
    if name in BUNDLES[:2]:
        assert set(FLAGS) <= set(_reads(held['contact'], 'sales'))
        assert 'logistics.budget' in _reads(held['project'], 'sales')
        assert 'name_first' in _reads(held['contact'], 'customer') and 'logistics.deadline' in _reads(held['project'], 'vendor')


def test_the_seed_and_the_migration_name_the_same_leaves():
    assert MIGRATION.INTERNAL == access.INTERNAL_LEAVES
    for model in access.INTERNAL_LEAVES:
        for role, block in access.resolve_roles(access.default_access(model)).items():
            if role in MIGRATION.OUTSIDE:
                assert not [p for p in block['view'] if access.figure_kind(p, model) == 'internal'], (model, role)


def _stored():
    return {'sets': {'customer_view': ['id', 'name_first', *FLAGS], 'all': ['id', *FLAGS]},
            'roles': {'customer': {'view': ['@customer_view'], 'edit': []}, 'buyer': {'view': ['@all'], 'edit': []},
                      'sales': {'view': ['@all'], 'edit': ['@all']}}}


def test_the_migration_narrows_the_releases_sets_and_leaves_staff_whole():
    after, notes = MIGRATION.without_internal('contact', _stored())
    assert _reads(after, 'customer') == ['id', 'name_first'] and _reads(after, 'buyer') == ['id']
    assert set(FLAGS) <= set(_reads(after, 'sales')) and len(notes) == 2
    assert MIGRATION.without_internal('contact', after) == (after, [])
    assert MIGRATION.without_internal('order', _stored()) == (_stored(), [])


@pytest.mark.parametrize('acc', [
    {'sets': {'our_buyers': ['id', 'role']}, 'roles': {'customer': {'view': ['@our_buyers'], 'edit': []}}},
    {'roles': {'customer': {'view': ['id', 'role'], 'edit': []}}},
])
def test_what_the_company_wrote_is_left_and_printed(acc):
    after, notes = MIGRATION.without_internal('contact', acc)
    assert after == acc and len(notes) == 1 and 'left as the company wrote it' in notes[0]


@pytest.mark.django_db
def test_an_installed_customer_no_longer_reads_them_on_their_own_contact(capsys):
    from django.apps import apps as registry
    from apps.orgs.models import OrgBase
    held = _held('init-bundle.json')['contact']
    before = {**held, 'sets': {**held['sets'], 'customer_view': sorted({*held['sets']['customer_view'], *FLAGS})}}
    row = Setting.objects.get(purpose='wc:model', parent_model='contact', is_active=True)
    Setting.objects.filter(pk=row.pk).update(config={**row.config, 'access': before})
    access.clear_cache()
    org = OrgBase.objects.create(company='Acme', org_type='customer', security_level=1)
    me = Contact.objects.create_user(email='me@internal.test', password=secrets.token_urlsafe(16), username='',
                                     name_first='Me', role='customer', customer_id=org.pk)
    client = Client()
    sign_in(client, me)

    def own():
        return client.get(f'/wcapi/contact/{me.pk}/').json()['data']['record']
    assert own()['role'] == 'customer'                         # as it was
    MIGRATION.forward(registry, None)
    assert 'definitions changed: 1' in capsys.readouterr().out
    record = own()
    assert record['name_first'] == 'Me'
    assert not {'role', 'is_staff', 'is_superuser', 'security_level', 'last_login', 'password'} & set(record)
    assert 'backup' not in (record.get('config') or {})
    access.clear_cache()
