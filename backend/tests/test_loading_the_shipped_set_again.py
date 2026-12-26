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
from apps.core.models import Report, Setting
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
