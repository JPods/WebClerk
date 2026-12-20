"""Every field a print form names is one its record has (2026-12-20). Ship To, Bill To and the Cash
Receipt's amount printed empty because the forms named fields no record carries, and nothing said so.

A name's first part must be a key of the record the browser is served, and the rest a leaf of that
field's schema (field_leaves). Held to it: the seeds, the shipped bundles, and what migration 0094
makes of a live database's forms. The browser's own default form is held by UniversalPrint.test.ts.
"""
import importlib
import json
import pathlib

import pytest
from django.conf import settings

from apps.core.management.commands.seed_draft_forms import DRAFTS
from apps.core.management.commands.seed_print_layouts import REPORT_LAYOUTS
from apps.core.services import field_leaves
from common.schemas.aspects import party_roles
from tests.helpers.auth import make_authenticated_client

pytestmark = pytest.mark.django_db
fix = importlib.import_module('apps.core.migrations.0094_print_forms_name_served_fields')
BACKEND = pathlib.Path(settings.BASE_DIR)
#: Put on an order's lines by the browser as it prints (UniversalPrint.withPacked).
PUT_ON_LINES = {'quantity.packed'}
fixture_statement = json.loads((BACKEND.parent / 'frontend/src/components/print/__fixtures__'
                                / 'customerStatement.json').read_text())['data']['statement']
#: Put on a customer by the browser as it prints a Statement (UniversalPrint.withStatement): the aged
#: receivables report's own figures. test_statement_prints.py holds the server to these names.
#: The Aging Report's rows are the aged receivables report's customers (UniversalPrint.withAging), each
#: with its unapplied payments. test_aging_report_unapplied.py holds the server to these names.
aged_customer = json.loads((BACKEND.parent / 'frontend/src/components/print/__fixtures__'
                            / 'agedReceivables.json').read_text())['data']['customers'][0]
AGED = {*aged_customer, *(f'aging.{group}' for group in aged_customer['aging'])}
STATEMENT, STATEMENT_LINE = set(fixture_statement) - {'lines'}, set(fixture_statement['lines'][0])


@pytest.fixture
def served():
    """model → the keys of the record the browser reads."""
    client, keys = make_authenticated_client(), {}

    def read(model):
        if model not in keys:
            cls = field_leaves.resolve_model(model)
            # The columns the API writes out are the same on every record: a blank one will do.
            record = cls.objects.create(**({'company': 'A'} if model == 'customer' else {}))
            reply = client.get(f'/wcapi/{model}/{record.pk}/')
            assert reply.status_code == 200, reply.content
            data = reply.json()['data']
            keys[model] = set(data.get('record', data))
        return keys[model]
    return read


def _names(form):
    """(line or document, section type, name) for every field the form names."""
    one_record = any(s['type'] == 'address_blocks' for s in form['sections'])
    for section in form['sections']:
        kind = section['type']
        if kind == 'conditional_text':
            continue                                    # rules in the report's config, checked by _rules
        fields = [*section.get('fields', []), *section.get('rows', []),
                  *[f for c in section.get('columns', []) for f in c.get('fields', [c])]]
        names = [f['field'] for f in fields] + [section[k] for k in ('group_by', 'subtitle_field') if section.get(k)]
        if kind in ('comments', 'conditions'):
            names.append(section['source'])
        for name in names:
            yield kind == 'line_items', 'statement' if kind == 'data_table' and one_record else kind, name


def _rules(config):
    """The fields a Statement's notices are chosen by."""
    for rule in (config.get('statement') or {}).get('comments') or []:
        if rule.get('when'):
            yield 'notice', rule['when'].split()[0]


def _wrong(model, form, served):
    wrong = []
    names = list(_names(form))
    if model == 'customer' and any(kind == 'data_table' and name.startswith('aging.') for _, kind, name in names):
        payment = [f['field'] for s in form['sections'] for f in s.get('detail', {}).get('fields', [])]
        return [f'aging: {name}' for _, kind, name in names
                if name not in (AGED if kind == 'data_table' else {'as_of_date'})] + [
                f'payment: {name}' for name in payment if name not in aged_customer['lines'][0]]
    for is_line, kind, name in names:
        if is_line:
            known = field_leaves.model_leaves(f'{model}_line')
            if name not in PUT_ON_LINES and not _is_leaf(known, name):
                wrong.append(f'{kind}: {name}')
            continue
        top, _, rest = name.partition('.')
        if kind == 'statement' or (model == 'customer' and top == 'statement'):
            if name not in STATEMENT_LINE if kind == 'statement' else rest not in STATEMENT:
                wrong.append(f'{kind}: {name}')
            continue
        if top not in served(model) or (rest and not _is_leaf(field_leaves.model_leaves(model), name)) \
                or (top in ('addresses', 'emails', 'phones') and model in fix.FIELDS and party_roles(model)
                    and rest.split('.')[0] not in party_roles(model)):
            wrong.append(f'{kind}: {name}')
    return wrong


def _is_leaf(known, name):
    return name in known['leaves'] or any(leaf.startswith(f'{name}.') for leaf in known['leaves'])


def _reports(node):
    if isinstance(node, dict):
        config = node.get('config')
        if isinstance(node.get('target_model'), str) and isinstance(config, dict) \
                and (config.get('form') or {}).get('sections'):
            yield node['target_model'], node.get('name'), config
        for child in node.values():
            yield from _reports(child)
    elif isinstance(node, list):
        for child in node:
            yield from _reports(child)


def _shipped():
    for bundle in ('init-bundle.json', 'demo-bundle.json'):
        for model, name, config in _reports(json.loads((BACKEND / bundle).read_text())):
            yield pytest.param(model, config, id=f'{bundle}:{name}')
    for number, form in REPORT_LAYOUTS.items():
        yield pytest.param(form['model'], {'form': form}, id=f'seed:{number}')
    for ida, (model, title, sections) in DRAFTS.items():
        yield pytest.param(model, {'form': {'sections': sections}}, id=f'draft:{ida} {title}')


SHIPPED = list(_shipped())


def test_there_are_forms_to_check():
    assert len(SHIPPED) > 40


@pytest.mark.parametrize('model,config', SHIPPED)
def test_every_name_is_a_field_of_its_record(model, config, served):
    assert _wrong(model, config['form'], served) == []
    assert [n for _, n in _rules(config) if n.partition('.')[::2] not in {('statement', k) for k in STATEMENT}] == []
    assert fix.respell(model, config) == config              # what the migration makes is what we ship


def _form(*sections):
    return {'form': {'sections': list(sections)}}


def test_the_cash_receipt_as_it_was_is_caught_and_corrected(served):
    old = _form(
        {'type': 'address_blocks', 'columns': [{'title': 'Received From', 'fields': [
            {'field': 'address_full', 'label': 'Where'}, {'field': 'config.cash_method'}, {'field': 'ida'}]}]},
        {'type': 'detail_fields', 'fields': [{'field': 'totals.total', 'label': 'Amount Received'}]})
    assert len(_wrong('cash', old['form'], served)) == 3
    new = fix.respell('cash', old)
    assert _wrong('cash', new['form'], served) == []
    assert new['form']['sections'][0]['columns'][0]['fields'] == [
        {'field': 'company.full_address', 'label': 'Where'}, {'field': 'method'}, {'field': 'ida'}]
    assert new['form']['sections'][1]['fields'] == [{'field': 'amount', 'label': 'Amount Received'}]


def test_what_a_model_does_not_record_is_taken_out_with_its_empty_section():
    got = fix.respell('workorder', _form(
        {'type': 'detail_fields', 'fields': [{'field': 'description'}]},
        {'type': 'totals', 'rows': [{'field': 'totals.labor'}, {'field': 'totals.total'}]}))
    assert got == _form({'type': 'totals', 'rows': [{'field': 'totals.total'}]})


def test_a_documents_lines_are_not_a_list_of_documents():
    got = fix.respell('workorder', _form(
        {'type': 'data_table', 'grand_totals': True, 'columns': [{'field': 'item.ida_item'}]}))
    assert got == _form({'type': 'line_items', 'show_footer_totals': True, 'columns': [{'field': 'item.ida_item'}]})


def test_a_form_of_another_shape_is_left_alone():
    for config in ({}, {'form': None}, {'template': 'x'}):
        assert fix.respell('order', config) == config


def test_the_sample_records_have_the_party_blocks_the_forms_name():
    for model in ('order', 'invoice', 'quote', 'purchase', 'workorder'):
        sample = json.loads((BACKEND / f'apps/core/sample_data/{model}.json').read_text())
        assert all(block['full_address'] for block in sample['addresses'].values())
        assert set(sample['addresses']) <= set(party_roles(model))
        assert 'ship_to' not in sample.get('config', {})
