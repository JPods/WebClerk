"""Q802 (Bill, 2026-12-28): the Setting wc:workbench_fields is retired. A generated row goes; one the company
changed stays and is named."""
import importlib
import re

import pytest
from django.apps import apps

from apps.core.models import Setting
from apps.core.services.access import REP_SETTINGS
from tests.shipped_reports import BACKEND

pytestmark = pytest.mark.django_db
migration = importlib.import_module('apps.core.migrations.0124_workbench_fields_is_retired')
GENERATED = {'list': ['id', 'ida', 'name'], 'detail': ['orders', 'id', 'ida', 'status', 'name', 'totals']}


def _row(model, config):
    return Setting.authorized_create(name=f'wb {model}', purpose='wc:workbench_fields', parent_model=model, config=config)


@pytest.mark.parametrize('config, stays', [
    (GENERATED, False),
    ({}, False),
    ({**GENERATED, 'list': ['id', 'name', 'ida']}, True),            # reordered
    ({**GENERATED, 'list': ['id', 'ida', 'name', 'status', 'totals']}, True),
    ({**GENERATED, 'db': {'list': []}}, True),
    ({'list': [{'field': 'ida', 'width': 80}], 'detail': ['ida']}, True),
])
def test_only_a_row_nobody_changed_is_removed(config, stays, capsys):
    row = _row('item', config)
    migration.forward(apps, None)
    assert Setting.objects.filter(pk=row.pk).exists() is stays
    assert (f'Setting {row.pk}' in capsys.readouterr().out) is stays
    migration.forward(apps, None)                      # again: nothing more
    assert Setting.objects.filter(pk=row.pk).exists() is stays


@pytest.mark.parametrize('own', [False, True])
def test_the_reps_list_loses_it_only_where_it_is_the_shipped_list(own):
    definition = Setting.objects.get(purpose='wc:model', parent_model='setting')
    named = migration.SHIPPED_REP_LIST + (['wc:approval'] if own else [])
    definition.config['access']['roles']['rep'] = {'view': ['@all'], 'edit': [], 'scope': {'purpose__in': list(named)}}
    Setting.objects.filter(pk=definition.pk).update(config=definition.config)
    migration.forward(apps, None)
    definition.refresh_from_db()
    after = definition.config['access']['roles']['rep']['scope']['purpose__in']
    assert after == (named if own else list(REP_SETTINGS))


def test_nothing_ships_or_reads_it():
    for name in ('init-bundle.json', 'demo-bundle.json', 'settings-bundle.json', '../settings-bundle.json'):
        assert not re.search(r'workbench_fields|model-workbench', (BACKEND / name).read_text()), name
    named = [str(p) for root in ('apps', 'common', '../frontend/src') for kind in ('*.py', '*.ts', '*.tsx')
             for p in (BACKEND / root).rglob(kind)
             if '/migrations/' not in str(p) and re.search(r'workbench_fields|model-workbench', p.read_text())]
    assert named == []
