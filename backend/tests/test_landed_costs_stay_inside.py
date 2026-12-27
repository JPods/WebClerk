"""Landed costs (freight, duty, handling, vat, and what is not spread yet) are what the company pays. Nobody
outside it reads them on an order, quote or invoice; staff and a rep do (Q741), and so does whoever reads a buying document."""
import importlib
import json
from pathlib import Path

import pytest

from apps.core.models import Setting
from apps.core.services import access

BACKEND = Path(__file__).resolve().parents[1]
MIGRATION = importlib.import_module('apps.core.migrations.0117_landed_costs_stay_inside')
FOUR = ['totals.freight', 'totals.duty', 'totals.handling', 'totals.vat']


def _reads(acc, role):
    return access.expand_sets(acc['roles'][role]['view'], acc.get('sets') or {})


def test_the_rule_knows_a_landed_cost_from_what_a_customer_is_charged():
    kind = access.figure_kind
    assert [kind(p) for p in (*FOUR, 'totals.unallocated.vat', 'allocations.freight', 'allocations.method.duty',
                              'lines.totals.landed.duty', 'totals.landed.vat')] == ['landed'] * 9
    assert [kind(p) for p in ('totals.shipping', 'totals.tax', 'totals.other', 'allocations.discount_amount',
                              'shipping.costs.customer', 'handling', 'config.landed_class.vat')] == [None] * 7
    assert kind('shipping.costs.freight') == 'freight'              # what a carrier charges us: a kind of its own
    assert not [leaf for leaf in access.PORTAL_TOTALS if kind(leaf)]


@pytest.mark.parametrize('name', ['init-bundle.json', 'settings-bundle.json', 'demo-bundle.json'])
def test_no_shipped_outside_role_reads_one(name):
    reached = []
    for row in json.loads((BACKEND / name).read_text())['settings']:
        acc = (row.get('config') or {}).get('access') if row.get('purpose') == 'wc:model' else None
        if not acc or row['parent_model'] in access.VENDOR_PRICE_MODELS:
            continue
        reached += [(row['parent_model'], role, leaf) for role in MIGRATION.OUTSIDE if role in acc.get('roles', {})
                    for leaf in _reads(acc, role) if MIGRATION.is_landed(leaf)]
    assert not reached, reached[:10]


def _stored(**more):
    return {'sets': {'customer_view': ['id', 'totals.total', *FOUR]},
            'roles': {'customer': {'view': ['@customer_view'], 'edit': [], 'scope': {'x': 1}},
                      'buyer': {'view': ['@customer_view', 'totals.tax'], 'edit': []}, **more}}


def test_the_migration_narrows_the_releases_set():
    after, notes = MIGRATION.without_landed('invoice', _stored())
    assert after['sets'] == {'customer_view': ['id', 'totals.total']}
    assert after['roles'] == _stored()['roles']
    assert notes == ['invoice: buyer, customer no longer read ' + ', '.join(FOUR)]
    assert MIGRATION.without_landed('invoice', after) == (after, [])                     # once is enough


def test_a_set_that_staff_read_too_stays_whole_for_them():
    acc = _stored(sales={'view': ['@customer_view'], 'edit': []})
    after, _ = MIGRATION.without_landed('order', acc)
    assert set(FOUR) <= set(_reads(after, 'sales'))
    assert not set(FOUR) & set(_reads(after, 'customer') + _reads(after, 'buyer'))
    assert MIGRATION.without_landed('order', after) == (after, [])


def test_a_rep_reads_them_and_a_customer_on_the_same_set_does_not():
    acc = {'sets': {'all': ['id', *FOUR], 'all_less_cost_margin': ['id', *FOUR]},
           'roles': {'admin': {'view': ['@all']}, 'rep': {'view': ['@all_less_cost_margin'], 'edit': []},
                     'customer': {'view': ['@all_less_cost_margin'], 'edit': []}}}
    after, _ = MIGRATION.without_landed('quote', acc)
    assert _reads(after, 'rep') == ['id', *FOUR] and _reads(after, 'customer') == ['id']
    del acc['roles']['customer']
    assert MIGRATION.without_landed('quote', acc) == (acc, [])


@pytest.mark.parametrize('key', ['order', 'quote', 'invoice'])
def test_the_seed_holds_them_from_outsiders_and_not_from_a_rep(key):
    acc = {'sets': {'all': ['id', *FOUR]}, 'roles': {r: {'view': ['@all'], 'edit': []} for r in ('admin', 'rep', *MIGRATION.OUTSIDE)}}
    ruled, _ = access.without_company_figures(key, acc)
    assert set(FOUR) <= set(_reads(ruled, 'rep')) and set(FOUR) <= set(_reads(ruled, 'admin'))
    assert not [role for role in MIGRATION.OUTSIDE if set(FOUR) & set(_reads(ruled, role))]


def test_a_set_made_for_outsiders_is_never_given_one_when_it_grows(monkeypatch):
    from apps.core.services import field_leaves
    monkeypatch.setattr(field_leaves, 'model_leaves', lambda key: {'leaves': ['id', 'zone', *FOUR], 'opaque': []})
    outsiders, reps = 'all_less_cost_margin_commission_process', 'all_less_cost_margin'
    after, _ = access.grown('order', {'sets': {'all': ['id'], outsiders: ['id'], reps: ['id']}, 'roles': {}})
    assert after['sets'][outsiders] == ['id', 'zone'] and set(FOUR) <= set(after['sets'][reps])


@pytest.mark.parametrize('name', ['init-bundle.json', 'settings-bundle.json'])
def test_a_shipped_rep_reads_them(name):
    held = {r['parent_model']: r['config']['access'] for r in json.loads((BACKEND / name).read_text())['settings']
            if r.get('purpose') == 'wc:model' and r['parent_model'] in ('order', 'quote', 'invoice')}
    assert len(held) == 3 and all(set(FOUR) <= set(_reads(acc, 'rep')) for acc in held.values())


@pytest.mark.parametrize('acc', [
    {'sets': {'our_customers': ['id', *FOUR]}, 'roles': {'customer': {'view': ['@our_customers'], 'edit': []}}},
    {'sets': {'all_less_private': ['id', *FOUR]}, 'roles': {'customer': {'view': ['@all_less_private'], 'edit': []}}},
    {'roles': {'customer': {'view': ['id', *FOUR], 'edit': []}}},
])
def test_what_the_company_wrote_is_left_and_printed(acc):
    after, notes = MIGRATION.without_landed('invoice', acc)
    assert after == acc
    assert len(notes) == 1 and 'left as the company wrote it' in notes[0] and 'totals.vat' in notes[0]


def test_a_buying_document_is_not_touched():
    assert MIGRATION.without_landed('receipt', _stored()) == (_stored(), [])


@pytest.mark.django_db
def test_the_migration_writes_the_stored_definitions(capsys):
    from django.apps import apps as registry
    row = Setting.objects.get(purpose='wc:model', parent_model='invoice', is_active=True)
    Setting.objects.filter(pk=row.pk).update(config={**row.config, 'access': _stored()})
    MIGRATION.forward(registry, None)
    row.refresh_from_db()
    assert row.config['access']['sets'] == {'customer_view': ['id', 'totals.total']}
    assert 'core.0117 invoice: buyer, customer no longer read' in capsys.readouterr().out
    access.clear_cache()
