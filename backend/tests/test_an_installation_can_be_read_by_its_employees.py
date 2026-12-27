"""As installed, only the owner could work: every Setting, Report, term, account and demo record was at
security_level 0, which the first read gate shows to an admin and a superuser alone (browser pass, 1 and 4)."""
import json
from pathlib import Path

import pytest
from django.apps import apps
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.core.services.package_manifest import stamp

BACKEND = Path(__file__).resolve().parents[1]
#: Ways out of the building and records of the machine's own: an admin's to read.
ADMINS = {'sync.Connection', 'sync.Bundle', 'core.Log'}


def _with_levels():
    return [M for M in apps.get_models() if not M._meta.proxy and M._meta.managed and M._meta.label not in ADMINS
            and any(f.name == 'security_level' for f in M._meta.concrete_fields)]


@pytest.mark.usefixtures('demo_data')
@pytest.mark.django_db
def test_every_record_of_a_fresh_installation_and_its_demo_is_seen_by_an_employee():
    from apps.core.services.access import LEVEL_CEILING
    call_command('seed_freshstart')
    call_command('unpack_init_bundle')
    installed = {M._meta.label: sorted(set(M._base_manager.values_list('security_level', flat=True))) for M in _with_levels()}
    # An item starts unpublished: publishing one is a deliberate act (access.PUBLISHED_MODELS).
    assert {label: found for label, found in installed.items() if found not in ([], [1]) and label != 'products.Item'} == {}
    assert installed['core.Setting'] == installed['core.Report'] == installed['accounts.Term'] == [1]
    before = set(apps.get_model('products.Item').objects.values_list('pk', flat=True))
    call_command('load_demo_data', input=str(BACKEND / 'demo-bundle.json'))
    lowest = min(LEVEL_CEILING.values())
    unseen = {M._meta.label: M._base_manager.exclude(security_level__range=(1, lowest)).exclude(
        pk__in=before if M._meta.label == 'products.Item' else ()).count() for M in _with_levels()}
    assert {label: n for label, n in unseen.items() if n} == {}


def test_no_shipped_record_is_at_a_level_no_role_can_read():
    data = json.loads((BACKEND / 'demo-bundle.json').read_text())['data']
    assert {(label, row['security_level']) for label, rows in data.items() if label not in ADMINS
            for row in rows if row.get('security_level') != 1 and 'security_level' in row} == set()


@pytest.mark.django_db
def test_a_file_brings_no_level_that_is_none():
    from apps.core.services.row_refusals import RowsRefused, refuse_rows
    for level in (984, 10, -1):
        with pytest.raises(RowsRefused, match='is no level'):
            refuse_rows({'products.Catalog': [{'name': 'x', 'security_level': level}]}, ['products.Catalog'], keeps_ids=False)
    refuse_rows({'products.Catalog': [{'name': 'x', 'security_level': 9}]}, ['products.Catalog'], keeps_ids=False)


@pytest.mark.usefixtures('demo_data')
@pytest.mark.django_db
def test_a_setting_that_is_refused_stops_the_load_and_is_named(tmp_path):
    """Two definitions of models WebClerk no longer has were refused, and the command ended as if all was well."""
    from apps.core.models import Setting
    row = {'uuid': '03d7d2cc-643d-4880-9910-991d01422b8e', 'ida': 'wc-model-gone', 'name': 'Gone', 'scope': 'system',
           'purpose': 'wc:model', 'parent_model': 'inventory_reservation', 'config': {}}
    good = {**row, 'uuid': '03d7d2cc-643d-4880-9910-991d01422b8f', 'ida': 'good', 'purpose': 'wc:good', 'parent_model': ''}
    path = tmp_path / 'b.json'
    path.write_text(json.dumps({'mode': 'preserve_ids', 'demo_source_tag': 't', 'data': {}, 'settings': [good, row]}))
    stamp(path, commit='')
    with pytest.raises(CommandError, match='1 of its settings are refused: wc-model-gone'):
        call_command('load_demo_data', input=str(path))
    assert not Setting.objects.filter(ida='good').exists()


@pytest.mark.django_db
def test_a_setting_somebody_hid_stays_hidden_when_it_is_saved():
    from apps.core.models import Report
    report = Report.objects.create(name='Hidden', security_level=0)
    report.save()
    assert Report.objects.get(pk=report.pk).security_level == 0
