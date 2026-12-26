"""record_import (the init set, a WC_HQ file, a settings upload) asks the one check every importer
makes, inside the transaction that writes (review of fix/w13: it was the importer that did not).
"""
import json
import uuid

import pytest
from django.db import connection

from apps.core.models import Contact, Setting
from apps.core.services import bundle_authority, row_refusals
from apps.core.services.record_import import import_records

pytestmark = pytest.mark.django_db


def test_the_shared_check_is_asked_in_the_writing_transaction(monkeypatch):
    seen = {}
    monkeypatch.setattr(row_refusals, 'refuse_rows', lambda data, allowed, *, keeps_ids: seen.update(
        data=data, allowed=list(allowed), keeps_ids=keeps_ids, in_transaction=connection.in_atomic_block,
        written=Contact.objects.filter(email='zz-probe@example.com').count()))
    row = {'id': 4, 'uuid': str(uuid.uuid4()), 'email': 'zz-probe@example.com', 'name_first': 'Zz',
           'customer': None, 'zz_not_a_field': 1}

    result = import_records('core.Contact', [row], match_on=('uuid',))

    assert result['created'] == 1 and not result['errors'], result
    assert seen['data'] == {'core.Contact': [{'uuid': row['uuid'], 'email': 'zz-probe@example.com', 'name_first': 'Zz',
                                              'customer_id': None}]}, 'what it would write, by column'
    assert seen['allowed'] == ['core.Contact'] and seen['keeps_ids'] is False
    assert seen['in_transaction'] and seen['written'] == 0, 'asked before anything is written, in that transaction'


def test_a_setting_is_judged_by_its_own_rule_and_the_list_says_so(monkeypatch):
    """The shared check's reader of ids in JSON refuses this release's own Settings and Reports; until
    it can read them, each is held by bundle_authority alone. Two labels, named, with the reason."""
    from apps.core.services import record_import
    assert set(record_import.JUDGED_BY_THEIR_OWN_RULE) == {'core.Setting', 'core.Report'}
    asked = []
    monkeypatch.setattr(row_refusals, 'refuse_rows', lambda *a, **k: asked.append(a))
    result = import_records('core.Setting', [{'uuid': str(uuid.uuid4()), 'ida': 'zz-probe', 'name': 'zz Probe',
                                              'purpose': 'zz:probe', 'config': {'zz': 'a'}}], match_on=('uuid',))
    assert result['created'] == 1 and asked == []
    assert Setting.objects.filter(purpose='zz:probe').exists()


def test_a_row_no_file_may_bring_stops_its_part_of_the_file():
    rows = [{'uuid': str(uuid.uuid4()), 'email': 'zz-plain@example.com', 'name_first': 'Zz'},
            {'uuid': str(uuid.uuid4()), 'email': 'zz-ri@example.com', 'is_superuser': True}]

    result = import_records('core.Contact', rows, match_on=('uuid',))

    assert result['created'] == 0 and len(result['errors']) == 2, result
    assert 'is_superuser' in result['errors'][0] and 'Nothing' in result['errors'][-1]
    assert not Contact.objects.filter(email__startswith='zz-').exists()


def test_a_dry_run_is_judged_the_same():
    result = import_records('core.Contact', [{'uuid': str(uuid.uuid4()), 'email': 'zz-ri@example.com', 'is_staff': True}],
                            match_on=('uuid',), dry_run=True)
    assert result['created'] == 0 and result['errors']


@pytest.mark.parametrize('name', ['init-bundle.json', 'settings-bundle.json'])
def test_this_releases_own_files_pass_the_shared_check(name):
    from apps.core.services.installation_init import BUNDLE_PARTS, load_bundle
    bundle = json.loads((bundle_authority.BACKEND / name).read_text(encoding='utf-8'))
    if isinstance(bundle, list) or 'settings' in bundle and not any(k in bundle for k, _ in BUNDLE_PARTS if k != 'settings'):
        from apps.core.services.setting_bootstrap import import_settings_bundle
        result = import_settings_bundle(bundle)
    else:
        result = load_bundle(bundle)
    refused = [e for e in result['errors'] if 'chart of accounts' not in e]
    assert not refused, refused[:5]


GRANT = {'roles': {'support': {'view': ['id'], 'edit': ['id'], 'delete': True}}}


def test_every_setting_it_loads_is_put_to_the_authority_rule():
    """Whoever calls it: the loader itself asks bundle_authority.refuse_authority."""
    rows = [{'uuid': str(uuid.uuid4()), 'ida': 'zz-plain', 'name': 'zz plain', 'purpose': 'zz:probe', 'config': {'zz': 'a'}},
            {'uuid': str(uuid.uuid4()), 'ida': 'zz-grant', 'name': 'zz grant', 'purpose': 'wc:model', 'parent_model': 'item',
             'config': {'access': GRANT}}]

    result = import_records('core.Setting', rows, match_on=('uuid',))

    assert result['created'] == 0 and result['updated'] == 0, result
    assert 'zz-grant' in result['errors'][0] and 'config.access' in result['errors'][0] and 'Nothing' in result['errors'][-1]
    assert not Setting.objects.filter(purpose='zz:probe').exists()
    roles = Setting.objects.get(purpose='wc:model', parent_model='item', is_active=True).config['access']['roles']
    assert 'support' not in roles


def test_every_report_it_loads_is_put_to_the_authority_rule():
    from apps.core.models import Report
    row = {'uuid': str(uuid.uuid4()), 'ida': 'zz-hooked', 'name': 'zz hooked', 'purpose': 'zz-probe',
           'config': {'hooks': {'model': 'item', 'before': [{'set': {'name': 'zz'}}]}}}

    result = import_records('core.Report', [row], match_on=('uuid',))

    assert result['created'] == 0 and 'config.hooks' in result['errors'][0], result
    assert not Report.objects.filter(ida='zz-hooked').exists()


def test_the_authority_rule_is_asked_with_the_records(monkeypatch):
    asked = []
    monkeypatch.setattr(bundle_authority, 'refuse_authority', lambda **rows: asked.append(rows))
    setting = {'uuid': str(uuid.uuid4()), 'ida': 'zz-probe', 'name': 'zz Probe', 'purpose': 'zz:probe', 'config': {}}
    import_records('core.Setting', [setting], match_on=('uuid',))
    import_records('core.Setting', [setting], match_on=('uuid',), operators_own=True)
    assert asked == [{'settings': [setting]}], "once: not for the operator's own file at the shell"
