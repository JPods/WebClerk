"""Alice's log of unusual transactions is the standard alice_observation list (Bill, 2026-12-20, Q422): the
money, the record and the records linked, and one stored search that finds them."""
import importlib
import json
from decimal import Decimal
from pathlib import Path

import pytest

from apps.ai_assistant.models.alice import AliceObservation
from apps.ai_assistant.services.watch_report import observe
from apps.core import layouts
from apps.core.management.commands.seed_search_presets import SEARCH_PRESETS
from apps.core.models import Report, Setting
from apps.core.services import access
from apps.transactions.models import Cash
from tests.helpers.auth import make_authenticated_client

BACKEND = Path(__file__).resolve().parents[1]
change = importlib.import_module('apps.core.migrations.0099_alice_log_names_the_money')
OLD = {
    'access': {'sets': {'all': ['id', 'message', 'config.is_new', 'record_id']},
               'roles': {'admin': {'view': ['@all'], 'edit': ['@all']}}},
    'layout': {
        'list': {'default': {'columns': [{'field': 'ida'}, {'field': 'message'}, {'field': 'resolved'}]}},
        'tabs': ['contacts', 'files'],
        'form': {'default': {'sections': [{'type': 'tabs', 'tabs': [{'label': 'files', 'content': 'files'}]}]}}},
    'behaviors': {'ida': {'type': 'readonly'}},
}


def _fields(config):
    return [c['field'] for c in config['layout']['list']['default']['columns']]


def test_an_installed_log_gains_the_money_the_record_and_the_tabs_once():
    new = change.with_log(OLD)
    assert _fields(new) == ['ida', 'message', 'target_model', 'record_id', 'config.amount', 'resolved']
    assert new['layout']['tabs'] == ['cash', 'receipt', 'purchase', 'contacts', 'files']
    tabs, = [s['tabs'] for s in new['layout']['form']['default']['sections']]
    assert [t['content'] for t in tabs] == ['cash', 'receipt', 'purchase', 'files']
    assert 'config.amount' in new['access']['sets']['all']
    assert change.with_log(new) == new, 'a second run changes nothing'


def test_a_column_for_a_name_no_observation_has_shows_the_message():
    old = json.loads(json.dumps(OLD))
    old['layout']['list']['default']['columns'] = [{'field': 'ida'}, {'field': 'name'}, {'field': 'status'}]
    assert _fields(change.with_log(old)) == ['ida', 'message', 'target_model', 'record_id', 'config.amount', 'status']


def test_a_role_that_does_not_see_the_message_is_given_nothing():
    seen = {'roles': {'rep': {'view': ['id', 'category']}, 'sales': {'view': ['message']},
                      'support': {'view': ['message', 'config']}}}
    roles = change.with_amount_seen(seen)['roles']
    assert [roles[r]['view'] for r in ('rep', 'sales', 'support')] == [
        ['id', 'category'], ['message', 'config.amount'], ['message', 'config']]


def test_the_bundles_the_layouts_and_the_seed_ship_the_same_log():
    for name in ('backend/init-bundle.json', 'backend/demo-bundle.json', 'backend/settings-bundle.json',
                 'settings-bundle.json'):
        data = json.loads((BACKEND.parent / name).read_text())
        config, = [s['config'] for s in data['settings']
                   if s['purpose'] == 'wc:model' and s['parent_model'] == 'alice_observation']
        assert change.with_log(config) == config, name
        assert {'message', 'target_model', 'record_id', 'config.amount'} <= set(_fields(config)), name
        reports = data.get('reports') or (data.get('data') or {}).get('core.Report')
        if reports:
            search, = [r for r in reports if r['uuid'] == change.SEARCH['uuid']]
            assert {k: search[k] for k in change.SEARCH} == change.SEARCH, name
    designed = json.loads(Path(layouts.DESIGNED).read_text())['alice_observation']
    assert change.with_log_layout(designed) == designed
    seeded, = [p for p in SEARCH_PRESETS if p['ida'] == change.SEARCH['ida']]
    assert seeded == {k: change.SEARCH[k] for k in seeded}


@pytest.mark.django_db
def test_the_log_finds_the_transaction_shows_its_amount_and_lists_the_cash():
    from django.apps import apps
    setting = Setting.objects.get(purpose='wc:model', parent_model='alice_observation')
    Setting.objects.filter(pk=setting.pk).update(config={**setting.config, 'layout': OLD['layout']})
    Report.objects.filter(target_model='alice_observation').delete()
    for _ in range(2):
        change.forward(apps, None)
    assert Report.objects.filter(target_model='alice_observation', purpose='search-stored').count() == 1
    setting.refresh_from_db()
    assert not access.validate_access('alice_observation', setting.config['access'])

    cash = Cash.objects.create(amount=Decimal('-40.00'), method='check', status='complete')
    AliceObservation.objects.all().delete()
    observe('anomaly', 'cash', 'moved', record_id=cash.pk, dedup_key='expense-to-payable:1', amount=Decimal('40'),
            links={'cash': [cash.pk]})
    observe('anomaly', 'order', 'Unlisted status values', dedup_key='select_unlisted_order_status')
    observe('coaching', 'quote', 'advice')
    client = make_authenticated_client()
    presets = client.get('/wcapi/_search_presets/', {'model_name': 'alice_observation'}).json()['data']['results']
    assert [(p['name'], p['rules']) for p in presets] == [('Unusual transactions', change.SEARCH['config']['rules'])]
    reply = client.get('/wcapi/alice_observation/', change.SEARCH['config']['filters'])   # what its rules send
    row, = reply.json()['data']['results']
    assert (row['message'], row['target_model'], row['record_id'], row['config']['amount']) == (
        'moved', 'cash', cash.pk, 40.0)
    assert [link['id'] for link in row['refs']['links']['cash']] == [cash.pk]


@pytest.mark.django_db
def test_a_new_database_waits_for_its_bundle():
    from django.apps import apps
    Setting.objects.filter(parent_model='alice_observation').delete()
    Report.objects.filter(target_model='alice_observation').delete()
    change.forward(apps, None)
    assert not Report.objects.filter(target_model='alice_observation').exists()
