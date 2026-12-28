"""Names use "_"; values use "-" (Bill, 2026-12-19, Q399). The shipped bundles and the model
choices hold no value that joins words with "_", and core/0092 respells the values it lists and
leaves a name with the same spelling alone."""
import importlib
import json
import re
from pathlib import Path

import pytest
from django.apps import apps
from django.db.migrations.loader import MigrationLoader

from apps.core.models import Action, Pending, Report, Setting
from apps.transactions.models import Cash

M = importlib.import_module('apps.core.migrations.0092_value_hyphens')
BACKEND = Path(__file__).resolve().parent.parent
BUNDLES = ('settings-bundle.json', 'init-bundle.json', 'demo-bundle.json')
JOINED = re.compile(r'[A-Za-z0-9]_[A-Za-z0-9]')

#: Lists whose options are names or another system's codes, not our values.
NAMES = {
    ('setting', 'purpose'),            # the keys settings are looked up by
    ('setting', 'terms'),              # terms codes: N30_2%N10
    ('ledger', 'model_name'), ('erosion', 'source_model'), ('erosion', 'parent_model'),
    ('', 'pay_action'), ('', 'profile3'),        # the card processor's codes
}
#: A shipping method a person typed.
RECORD_NAME = re.compile(r'^test_4%$')


def _lists(node, model):
    """(model, field, value) of every select list and behavior option in a Setting's config."""
    if isinstance(node, dict):
        for key, value in node.items():
            fields = value if key in ('selectlists', 'select_lists', 'behaviors') and isinstance(value, dict) else {}
            for field, options in fields.items():
                options = options.get('options') if isinstance(options, dict) else options
                for option in options if isinstance(options, list) else []:
                    yield model, field, option.get('value') if isinstance(option, dict) else option
            yield from _lists(value, model)
    elif isinstance(node, list):
        for value in node:
            yield from _lists(value, model)


@pytest.mark.parametrize('name', BUNDLES)
def test_no_shipped_list_offers_a_value_with_an_underscore(name):
    bundle = json.loads((BACKEND / name).read_text())
    rows = bundle['settings'] + bundle.get('data', {}).get('core.Setting', [])
    offered = {o for s in rows for o in _lists(s.get('config'), s.get('parent_model') or '')}
    assert offered
    assert not {(m, f, v) for m, f, v in offered if isinstance(v, str) and JOINED.search(v)
                and (m, f) not in NAMES and not RECORD_NAME.match(v)}


@pytest.mark.parametrize('name', BUNDLES)
def test_a_shipped_bundle_is_already_converted(name):
    bundle = json.loads((BACKEND / name).read_text())
    for s in bundle['settings']:
        config = M.setting_config(s.get('config'), purpose=s.get('purpose'), name=s.get('name'),
                                  parent_model=s.get('parent_model'))
        assert config == s.get('config'), s['name']
    for report in bundle.get('reports', []):
        assert M.record('report', report) == report, report.get('name')


def test_no_model_choice_is_a_value_with_an_underscore():
    found = {(m._meta.model_name, f.name, c[0]) for m in apps.get_models() for f in m._meta.concrete_fields
             for c in f.flatchoices or [] if isinstance(c[0], str) and JOINED.search(c[0])
             and m._meta.app_label != 'django_celery_beat'}
    assert {(m, f) for m, f, _ in found} <= NAMES, found


def test_the_map_names_models_and_fields_that_exist():
    for key, (app, name) in M.MODELS.items():
        fields = {f.name for f in apps.get_model(app, name)._meta.concrete_fields}
        assert key == 'requisition' or set(M.COLUMNS.get(key, {})) <= fields, key


def test_a_name_with_the_same_spelling_stays():
    line = M.record('invoice_line', {'line_type': 'finance_charge', 'name': 'finance_charge',
                                     'totals': {'finance_charge': 5, 'rate_source': 'item_exempt'}})
    assert line == {'line_type': 'finance-charge', 'name': 'finance_charge',
                    'totals': {'finance_charge': 5, 'rate_source': 'item-exempt'}}
    account = M.record('gl_account', {'type': 'other_income', 'ida': '6500-bad_debt',
                                      'metadata': {'role': 'other_income'}})
    assert account == {'type': 'other-income', 'ida': '6500-bad_debt', 'metadata': {'role': 'other_income'}}
    assert M.record('ledger', {'model_name': 'credit_memo', 'status': 'on_hold'}) == {
        'model_name': 'credit_memo', 'status': 'on-hold'}
    assert M.record('cash', {'category': 'credit_memo'}) == {'category': 'credit-memo'}
    serial = M.record('serial', {'status': 'in_service', 'warranty': {
        'started_by': 'shelf_life', 'shelf_life': {'days': 90}}})
    assert serial['warranty'] == {'started_by': 'shelf-life', 'shelf_life': {'days': 90}}
    catalog = M.record('catalog_line', {'adjustment_type': 'price_level', 'price_level': 'price_level'})
    assert catalog == {'adjustment_type': 'price-level', 'price_level': 'price_level'}


def test_a_definition_converts_its_lists_and_not_its_fields():
    config = {
        'selectlists': {'line_type': [{'value': 'finance_charge', 'label': 'finance_charge'}],
                        'status': [{'value': 'on_hold', 'label': 'On hold'}, {'value': 'on-hold', 'label': 'x'}],
                        'mine': [{'value': 'my_own', 'label': 'Mine'}]},
        'behaviors': {'status': {'options': [{'value': 'in_progress', 'label': 'In Progress'}]}},
        'locked_statuses': ['on_hold'], 'status_transitions': {'on_hold': ['in_progress', 'paid']},
        'access': {'sets': {'all': ['finance_charge', 'totals.finance_charge']}},
        'layouts': {'detail': [{'field': 'status', 'options': ['open', 'in_progress']}]}}
    out = M.setting_config(config, purpose='wc:model', name='x', parent_model='invoice_line')
    assert out['selectlists']['line_type'] == [{'value': 'finance-charge', 'label': 'finance-charge'}]
    assert [o['value'] for o in out['selectlists']['status']] == ['on-hold']
    assert out['selectlists']['mine'] == config['selectlists']['mine']
    assert out['behaviors']['status']['options'][0] == {'value': 'in-progress', 'label': 'In Progress'}
    assert out['locked_statuses'] == ['on-hold']
    assert out['status_transitions'] == {'on-hold': ['in-progress', 'paid']}
    assert out['access'] == config['access']
    assert out['layouts']['detail'][0]['options'] == ['open', 'in-progress']
    assert M.setting_config(out, purpose='wc:model', name='x', parent_model='invoice_line') == out


def test_a_saved_filter_is_read_by_the_model_it_reports_on():
    report = {'target_model': 'document', 'category': 'customer_facing', 'config': {
        'filter': {'status__in': 'open,needs_review'},
        'request_filters': {'p': {'field': 'config__purpose', 'value': 'support_qa', 'lookup': 'exact'}}},
        'refs': {'keywords': ['customer_facing', 'needs_review', 'zebra']}}
    out = M.record('report', report)
    assert out['config']['filter'] == {'status__in': 'open,needs-review'}
    assert out['config']['request_filters']['p']['value'] == 'support-qa'
    assert out['refs']['keywords'] == ['customer-facing', 'needs-review', 'zebra']


def test_keywords_are_rebuilt_from_the_record():
    out = M.record('document', {'purpose': 'support_qa', 'name': 'The support_qa door', 'status': 'needs_review',
                                'refs': {'keywords': ['needs_review', 'order_line', 'support_qa', 'supportqa']}})
    # the name still gives support_qa, so both words stay; a word no value gave is untouched
    assert out['refs']['keywords'] == ['needs-review', 'order_line', 'support-qa', 'support_qa', 'supportqa']


def test_a_kanban_week_changes_as_a_category_and_stays_as_a_name():
    assert M.record('project', {'category': 'kanban_2026-01-07', 'name': 'kanban_2026-01-07'}) == {
        'category': 'kanban-2026-01-07', 'name': 'kanban_2026-01-07'}


def test_a_source_name_is_a_campaign_except_on_a_cross_reference():
    assert M.record('order', {'source_name': 'trade_show'}) == {'source_name': 'trade-show'}
    assert M.record('item_xref', {'source_name': 'trade_show'}) == {'source_name': 'trade_show'}


@pytest.mark.django_db
def test_a_campaign_and_the_records_that_name_it_change_together():
    Campaign = apps.get_model('support', 'Campaign')
    Campaign.objects.filter(name__in=['trade_show', 'trade-show', 'cold_call', 'cold-call']).delete()
    renamed = Campaign.objects.create(name='trade_show', status='active')
    merged, kept = (Campaign.objects.create(name=n, status='active') for n in ('cold_call', 'cold-call'))

    M._campaigns(apps, 'default')
    for campaign in (renamed, merged, kept):
        campaign.refresh_from_db()
    assert (renamed.name, renamed.status) == ('trade-show', 'active')
    assert (merged.name, merged.status, kept.status) == ('cold_call', 'closed', 'active')


@pytest.mark.django_db
def test_the_migration_converts_rows_once():
    action = Action.objects.create(purpose='x', status='open', action={'en': 'a'})
    Action.objects.filter(pk=action.pk).update(
        purpose='warranty_claim', status='in_progress', refs={'links': {}, 'tags': ['ui_ux']},
        config={'serial': {'outcome': 'to_stock', 'status': 'to_stock'}})
    cash = Cash.objects.create(type='cash-in', amount=5)
    Cash.objects.filter(pk=cash.pk).update(type='cash_in', method='write_off', metadata={
        'type': 'write_off', 'gl_accounts': {'event': 'cash_received', 'postings': [
            {'purpose': 'write_off'}, {'purpose': 'accounts_receivable'}]}})
    moved = Pending.objects.create(model_name='item', record_id='1', purpose='p')
    Pending.objects.filter(pk=moved.pk).update(purpose='links_refresh', changes={'kind': 'cash_application'})
    report = Report.objects.create(name='r', target_model='action')
    Report.objects.filter(pk=report.pk).update(purpose='search_stored', config={'filter': {'status': 'on_hold'}})
    definition = Setting.objects.filter(purpose='wc:model', parent_model='linkage').first()
    Setting.objects.filter(pk=definition.pk).update(config={'selectlists': {'purpose': ['user_defined', 'order_line']}})

    class Editor:
        class connection:
            alias = 'default'
    migrated = MigrationLoader(None).project_state().apps
    for _ in range(2):
        M.forward(migrated, Editor)
        action.refresh_from_db(); cash.refresh_from_db(); moved.refresh_from_db()
        report.refresh_from_db(); definition.refresh_from_db()
        assert (action.purpose, action.status) == ('warranty-claim', 'in-progress')
        assert action.config['serial'] == {'outcome': 'to-stock', 'status': 'to_stock'}
        assert action.refs['tags'] == ['ui-ux']
        assert (cash.type, cash.method, cash.metadata['type']) == ('cash-in', 'write-off', 'write-off')
        assert cash.metadata['gl_accounts'] == {'event': 'cash-received', 'postings': [
            {'purpose': 'write-off'}, {'purpose': 'accounts_receivable'}]}
        assert moved.purpose == 'links-refresh' and moved.changes == {'kind': 'cash-application'}
        assert report.purpose == 'search-stored' and report.config['filter'] == {'status': 'on-hold'}
        assert definition.purpose == 'wc:model'
        assert definition.config['selectlists']['purpose'] == ['user-defined', 'order_line']
