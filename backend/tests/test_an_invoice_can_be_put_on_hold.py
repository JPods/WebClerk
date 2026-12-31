"""An invoice can be put on hold from its screen, and one on hold is not journalized (Bill, Q902: "yes").

on-hold holds every kind that posts (Q873); the invoice's shipped status list did not have the word. It is on the four
shipped lists now, and transactions 0098 adds it to an installed one. A cash record's list is left for the next release.

What an invoice on hold does with a payment applied to it is pinned here as it is, unchanged: the payment applies and
the balance falls; the status stays on-hold (payment in full moves only a status no person chose:
totals_compute.PAID_FROM); it is not journalized until a person sets it to released."""
import copy
import json
from importlib import import_module

import pytest

from apps.core.models import Setting
from apps.core.services import definition
from apps.core.services.save import save_record
from apps.core.services.verbs import run_command
from apps.orgs.models import Customer
from tests.test_what_keeps_a_document_out_of_the_gl import BACKEND, _document, _post, _refused, admin  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]
BUNDLES = ('init-bundle.json', 'demo-bundle.json', 'settings-bundle.json', '../settings-bundle.json')


def _shipped(name, model='invoice'):
    return next(s for s in json.loads((BACKEND / name).read_text())['settings']
                if s.get('purpose') == 'wc:model' and s.get('parent_model') == model)


def _install(shipped):
    Setting.objects.filter(purpose='wc:model', parent_model=shipped['parent_model']).delete()
    return Setting.authorized_create(name=shipped['name'], parent_model=shipped['parent_model'], purpose='wc:model',
                                     scope='system', config=copy.deepcopy(shipped['config']))


@pytest.fixture
def shipped_list():
    _install(_shipped('init-bundle.json'))
    definition.clear()
    yield
    definition.clear()


@pytest.mark.parametrize('name', BUNDLES)
def test_each_shipped_invoice_list_holds_it_once_and_its_two_lists_agree(name):
    config = _shipped(name)['config']
    listed = [o['value'] for o in config['selectlists']['status']]
    assert listed.count('on-hold') == 1
    options = (config.get('behaviors') or {}).get('status', {}).get('options')
    assert options is None or [o['value'] if isinstance(o, dict) else o for o in options] == listed


@pytest.mark.parametrize('name', BUNDLES)
def test_a_cash_records_shipped_list_is_as_it_was(name):
    assert 'on-hold' not in [o['value'] for o in _shipped(name, 'cash')['config']['selectlists']['status']]


def test_an_invoice_put_on_hold_on_the_shipped_list_is_not_journalized_until_it_is_let_go(admin, shipped_list):  # noqa: F811
    invoice = _document('invoice', 'open')
    out = save_record(admin, {'id': invoice.pk, 'status': 'on-hold'}, model_key='invoice')
    invoice.refresh_from_db()
    assert invoice.status == 'on-hold', out
    refused = _refused(admin, 'invoice', invoice)
    assert 'a person put it on hold' in refused.message and 'set its status to released' in refused.message
    save_record(admin, {'id': invoice.pk, 'status': 'released'}, model_key='invoice')
    invoice.refresh_from_db()
    assert _post(admin, 'invoice', invoice)['created'] and invoice.dt_journaled


def test_a_payment_applies_to_an_invoice_on_hold_which_stays_on_hold_and_out_of_the_gl(admin, shipped_list):  # noqa: F811
    buyer = Customer.objects.create(company='Held Payer')
    invoice = save_record(admin, {
        'customer': buyer.pk, 'terms': 'N30', 'finance': {'sales_tax_rate': 0}, 'status': 'on-hold',
        'lines': [{'item': {'description': 'Work'}, 'quantity': {'active': 1}, 'price': {'unit': 100}}]},
        model_key='invoice').obj
    cash = save_record(admin, {'type': 'cash-in', 'amount': 100, 'method': 'check', 'customer': buyer.pk},
                       model_key='cash').obj
    run_command(admin, 'apply_balance', 'invoice', invoice.pk, {'rule': 'cash', 'cash_id': cash.pk, 'amount': '100'})
    invoice.refresh_from_db()
    assert float(invoice.totals['balance']) == 0 and invoice.status == 'on-hold'       # paid in full, and still the person's word
    assert _refused(admin, 'invoice', invoice).code == 'journal_held'
    assert _post(admin, 'cash', cash)['created']                                        # the payment itself posts
    save_record(admin, {'id': invoice.pk, 'status': 'released'}, model_key='invoice')
    invoice.refresh_from_db()
    assert _post(admin, 'invoice', invoice)['created'] and invoice.dt_journaled
    assert float(invoice.totals['balance']) == 0


def test_an_installed_invoice_list_gains_it_once_and_keeps_its_own():
    from django.apps import apps
    migration = import_module('apps.transactions.migrations.0098_an_invoice_can_be_put_on_hold')
    ours = [{'label': 'Ours', 'value': 'ours'}]
    invoice = _install({'name': 'i', 'parent_model': 'invoice', 'config': {'selectlists': {'status': list(ours)}, 'behaviors': {
        'status': {'options': ['ours']}}, 'mine': 1}})
    cash = _install({'name': 'c', 'parent_model': 'cash', 'config': {'selectlists': {'status': list(ours)}}})
    for _ in range(2):
        migration.add(apps, None)
        invoice.refresh_from_db(), cash.refresh_from_db()
        assert invoice.config['selectlists']['status'] == [*ours, {'label': 'on-hold', 'value': 'on-hold'}]
        assert invoice.config['behaviors']['status']['options'] == ['ours', 'on-hold'] and invoice.config['mine'] == 1
        assert cash.config['selectlists']['status'] == ours
    has_it = [{'label': 'Held', 'value': 'on-hold'}]
    kept = _install({'name': 'i', 'parent_model': 'invoice', 'config': {'selectlists': {'status': list(has_it)}}})
    migration.add(apps, None)
    kept.refresh_from_db()
    assert kept.config['selectlists']['status'] == has_it
    empty = _install({'name': 'i', 'parent_model': 'invoice', 'config': {'selectlists': {'status': []}}})
    migration.add(apps, None)
    empty.refresh_from_db()
    assert empty.config['selectlists']['status'] == []
