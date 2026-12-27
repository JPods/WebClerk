"""Removing the demo data takes the demo mark off the company profile, in the same transaction.

The mark (company profile config.data_set.kind) is what lets a repair delete a cash application and
rebuild stock, and what sends mail to the tester. A company that tried the demo, removed it and
entered its own records kept it: its journal was still disposable (review of fix/w14, F1)."""
import json
from io import StringIO

import pytest
from django.core.management import CommandError, call_command

from apps.core.models import Action, Setting
from apps.core.services import data_set
from apps.products.models import Item, Serial
from apps.transactions.services.cash.cash_door import CashDoorError, delete_orphan_application

pytestmark = pytest.mark.django_db


def _sample(source='demo-baseline', **values):
    return Action.objects.create(ida=f'act-{source}', refs={'demo_source': source}, **values)


def test_the_mark_goes_with_the_last_demo_row(demo_data):
    _sample()
    before = dict(Setting.objects.get(pk=demo_data.pk).config)
    assert data_set.is_demo()
    out = StringIO()
    call_command('remove_demo_data', stdout=out)
    assert data_set.database_kind() == ''
    assert data_set.data_set_kind() == 'live' and not data_set.is_disposable()
    assert 'DATA_SET_KIND' in out.getvalue()                    # the owner is told what .env must now say
    after = Setting.objects.get(pk=demo_data.pk).config
    assert {k: v for k, v in after.items() if k != 'data_set'} == {k: v for k, v in before.items() if k != 'data_set'}
    with pytest.raises(CashDoorError, match='this one is live'):
        delete_orphan_application(0, 'test')


def test_the_tool_report_says_so_in_its_json(demo_data):
    _sample()
    out = StringIO()
    call_command('remove_demo_data', json=True, stdout=out)
    said = out.getvalue()
    assert json.loads(said[said.index('{'):])['demo_mark_cleared'] is True


def test_a_dry_run_and_a_refused_removal_leave_the_mark(demo_data):
    _sample()
    call_command('remove_demo_data', dry_run=True)
    assert data_set.is_demo()
    item = Item.objects.create(name='Pod', ida='POD-M', refs={'demo_source': 'demo-baseline'})
    Serial.objects.create(item_id=item.pk, item_ida='POD-M', serial_ida='MINE-M')
    with pytest.raises(CommandError, match='Nothing removed'):
        call_command('remove_demo_data')
    assert data_set.is_demo()


def test_the_mark_stays_while_another_demo_dataset_is_here(demo_data):
    _sample()
    _sample('another-bundle')
    call_command('remove_demo_data')
    assert data_set.is_demo()
    call_command('remove_demo_data', source='another-bundle')
    assert data_set.database_kind() == ''


def test_a_mark_that_cannot_be_cleared_takes_the_removal_back(demo_data, monkeypatch):
    sample = _sample()

    def refused():
        raise RuntimeError('no')
    monkeypatch.setattr(data_set, 'clear_demo_mark', refused)
    with pytest.raises(RuntimeError):
        call_command('remove_demo_data')
    assert Action.objects.filter(pk=sample.pk).exists() and data_set.is_demo()


@pytest.mark.parametrize('kind', ['training', 'dev'])
def test_a_mark_somebody_gave_for_another_reason_stays(demo_data, settings, kind):
    settings.DATA_SET_KIND = kind
    call_command('mark_data_set', kind, '--apply')
    _sample()
    call_command('remove_demo_data')
    assert data_set.data_set_kind() == kind


def test_a_live_installation_cannot_become_demo(demo_data, settings):
    """After the removal, on a server whose .env says live: neither the command nor a mark is believed."""
    _sample()
    call_command('remove_demo_data')
    settings.DATA_SET_KIND = 'live'
    with pytest.raises(CommandError, match='Nothing was written'):
        call_command('mark_data_set', 'demo', '--apply')
    assert data_set.database_kind() == ''
    company = Setting.objects.get(pk=demo_data.pk)
    company.config = {**company.config, 'data_set': {'kind': 'demo'}}
    company.save()
    assert data_set.data_set_kind() == 'live' and not data_set.is_disposable()
