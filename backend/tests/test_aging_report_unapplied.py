"""The Aging Report shows each customer's unapplied payments (Bill, 2026-12-20: "It is a flag to apply the
payment or correct the payment data"). Its rows are the aged receivables report's customers; what is not
applied is the payments' own `available`, never an age group.
"""
import importlib
import json
from decimal import Decimal

import pytest
from django.db.models import Sum

from apps.accounts.models import Ledger
from apps.accounts.services.aged_receivables import NO_CUSTOMER, aged_receivables_report, unapplied_payments
from apps.core.management.commands.seed_print_layouts import REPORT_LAYOUTS
from apps.core.views.manage_view import _get_receivable_aging
from apps.orgs.models import OrgBase
from apps.transactions.models import Cash
from tests.helpers.auth import make_authenticated_client
from tests.test_settlement_from_journal import _customer, _invoice, _pay
from tests.test_statement_prints import BACKEND, _late, receivables_settings  # noqa: F401  (autouse)

pytestmark = pytest.mark.django_db


def _cash(amount, **who):
    return Cash.objects.create(amount=Decimal(amount), **who)


def _rows(**kw):
    return {c['id']: c for c in aged_receivables_report(**kw)['customers']}


def _change():
    return importlib.import_module('apps.core.migrations.0097_aging_report_shows_unapplied')


def test_unapplied_stays_out_of_the_age_groups_and_the_net_follows_it():
    buyer = _customer('Holds Credit')
    _late(_invoice(buyer, 100.00), 45)
    part = _invoice(buyer, 30.00)
    _pay(part, buyer, '30.00')
    _cash('20.00', customer_id=buyer.pk)
    mine = _rows()[buyer.pk]
    assert (mine['aged'], mine['aging']['credits'], mine['balance_due']) == (100.0, -20.0, 80.0)
    assert mine['aging']['period_2'] == 100.0 and mine['not_due'] == 0.0
    buyer.refresh_from_db()
    assert -mine['aging']['credits'] == buyer.financial['customer']['deposits']['unapplied']


def test_the_totals_are_aged_less_unapplied():
    buyer, ahead = _customer('Owes'), _customer('Paid Ahead')
    _late(_invoice(buyer, 100.00), 5)
    _cash('20.00', customer_id=ahead.pk)
    _cash('7.00')
    report = aged_receivables_report()
    totals, customers = report['grand_totals'], report['customers']
    assert (sum(c['aged'] for c in customers), totals['credits'], totals['balance_due']) == (100.0, -27.0, 73.0)
    assert _get_receivable_aging({})['totals']['total'] == 73.0


def test_a_customer_with_payments_and_no_open_invoice_is_listed():
    buyer = _customer('Only Cash')
    _cash('20.00', customer_id=buyer.pk)
    mine = _rows()[buyer.pk]
    assert (mine['aged'], mine['aging']['credits'], mine['balance_due']) == (0.0, -20.0, -20.0)


def test_a_payment_that_matches_what_is_owed_is_still_listed():
    """Net nothing is not nothing to do: the payment waits to be applied."""
    buyer = _customer('Evens Out')
    _invoice(buyer, 20.00)
    _cash('20.00', customer_id=buyer.pk)
    mine = _rows()[buyer.pk]
    assert (mine['aged'], mine['balance_due']) == (20.0, 0.0)


def test_money_paid_to_a_customer_raises_the_net_and_cancelling_payments_still_show():
    buyer = _customer('Refunded')
    _cash('-30.00', customer_id=buyer.pk)
    mine = _rows()[buyer.pk]
    assert (mine['aged'], mine['aging']['credits'], mine['balance_due'], mine['days_past_due']) == (0.0, 30.0, 30.0, 0)
    _cash('30.00', customer_id=buyer.pk)
    mine = _rows()[buyer.pk]
    assert (mine['balance_due'], sorted(p['balance'] for p in mine['lines'])) == (0.0, [-30.0, 30.0])


def test_payments_that_name_no_customer_have_their_own_line_last():
    buyer = _customer('Zebra')
    _cash('5.00', customer_id=buyer.pk)
    lost = _cash('17.00')
    last = aged_receivables_report()['customers'][-1]
    assert (last['id'], last['company'], last['balance_due']) == (None, NO_CUSTOMER, -17.0)
    assert [(p['number'], p['original'], p['balance']) for p in last['lines']] == [(lost.ida, -17.0, -17.0)]
    assert None not in _rows(customer_ids=[buyer.pk]), "one customer's report is theirs alone"


def test_open_invoices_that_name_no_customer_are_on_that_line_and_the_net_is_the_whole_ledger():
    buyer = _customer('Named')
    _late(_invoice(buyer, 100.00), 5)
    _cash('20.00', customer_id=buyer.pk)
    _cash('17.00')
    lost = _invoice(buyer, 60.00)
    type(lost).objects.filter(pk=lost.pk).update(customer_id=None)
    Ledger.objects.filter(model_name='invoice', parent_id=lost.pk).update(org_id=None)
    report = aged_receivables_report()
    last = report['customers'][-1]
    assert (last['company'], last['aged'], last['balance_due']) == (NO_CUSTOMER, 60.0, 43.0)
    assert lost.ida in [line['number'] for line in last['lines']]
    whole = Ledger.objects.filter(source='AR').aggregate(n=Sum('value_available'))['n']
    assert Decimal(str(report['grand_totals']['balance_due'])) == whole == 123
    assert None not in _rows(customer_ids=[buyer.pk]), "one customer's report is theirs alone"


def test_a_customer_whose_open_items_cancel_is_listed():
    buyer = _customer('Memo To Apply')
    _invoice(buyer, 50.00), _invoice(buyer, -50.00)
    mine = _rows()[buyer.pk]
    assert (mine['balance_due'], len(mine['lines'])) == (0.0, 2)


def test_a_payment_on_an_invoice_is_that_invoices_customers():
    buyer = _customer('By Invoice')
    cash = _cash('9.00', invoice_id=_invoice(buyer, 50.00).pk)
    assert [r['parent_id'] for r in unapplied_payments([buyer.pk])] == [cash.pk]


def test_money_paid_out_is_not_a_payment_of_no_customer():
    seller = OrgBase.objects.create(company='Seller', org_type='vendor', is_active=True)
    _cash('-50.00', vendor_id=seller.pk)
    _cash('-8.00')
    _cash('6.00', status='failed')
    assert unapplied_payments() == []


def test_the_payment_is_believed_before_its_ledger_echo():
    buyer = _customer('Echo')
    cash = _cash('20.00', customer_id=buyer.pk)
    Ledger.objects.filter(model_name='cash', parent_id=cash.pk).update(value_available=Decimal('-999'))
    Ledger.objects.create(model_name='cash', source='AR', parent_id=cash.pk + 9999, org_id=buyer.pk,
                          value_original=Decimal('-5'), value_available=Decimal('-5'))
    assert _rows()[buyer.pk]['aging']['credits'] == -20.0


def test_the_browsers_aging_reply_is_the_one_the_server_gives():
    buyer = _customer('Shape')
    _invoice(buyer, 40.00)
    _cash('5.00', customer_id=buyer.pk)
    reply = make_authenticated_client().get('/wcapi/reports/aged_receivables/')
    assert reply.status_code == 200, reply.content
    fixture = json.loads((BACKEND.parent / 'frontend/src/components/print/__fixtures__'
                          / 'agedReceivables.json').read_text())
    got, fixture = reply.json(), {k: v for k, v in fixture.items() if k != '_about'}
    assert set(got) == set(fixture) and set(got['data']) == set(fixture['data'])
    ours, theirs = got['data']['customers'][0], fixture['data']['customers'][0]
    assert set(ours) == set(theirs) and set(ours['lines'][0]) == set(theirs['lines'][0])
    assert set(ours['aging']) == set(theirs['aging'])


def test_a_company_without_receivables_settings_is_told_what_is_missing(receivables_settings):  # noqa: F811
    from apps.core.models import Setting
    Setting.objects.filter(pk=receivables_settings.pk).update(config={})
    reply = make_authenticated_client().get('/wcapi/reports/aged_receivables/')
    assert reply.status_code == 400 and 'config.receivables' in reply.json()['message'], reply.content


# ── The report a database already holds ─────────────────────────────────────────────

MONEY = {'align': 'right', 'format': 'currency'}
OLD = {'form': {'model': 'customer', 'sections': [
    {'type': 'data_table', 'group_by': 'attention_rep', 'columns': [
        {'field': 'ida', 'label': 'Account #'},
        {'field': 'company', 'label': 'Customer'},
        {'field': 'financial.customer.balances.current', 'label': 'Current', **MONEY},
        {'field': 'financial.customer.aging.period_1', 'label': '1-30', **MONEY},
        {'field': 'financial.customer.aging.period_2', 'label': '31-60', **MONEY},
        {'field': 'financial.customer.aging.period_3', 'label': '61+', **MONEY},
        {'field': 'financial.customer.balances.due', 'label': 'Total', **MONEY}]},
    {'type': 'footer', 'fields': [{'field': 'dt_created', 'label': 'Report Date', 'format': 'date'}]}]}}


def test_the_stored_report_becomes_the_shipped_one():
    from django.apps import apps
    from apps.core.models import Report
    stored = Report.objects.create(name='My Aging', target_model='customer', output_type='print', config=OLD)
    _change().forward(apps, None)
    new = Report.objects.get(pk=stored.pk).config
    table, footer = new['form']['sections']
    shipped = {s['type']: s for s in REPORT_LAYOUTS[410]['sections']}
    plain = [{k: v for k, v in c.items() if k not in ('width', 'align')} for c in shipped['data_table']['columns']]
    assert [{k: v for k, v in c.items() if k != 'align'} for c in table['columns']] == plain
    assert table['detail'] == shipped['data_table']['detail'] and footer == shipped['footer']
    assert _change().with_unapplied(new) == new


def test_a_report_with_a_companys_own_columns_is_left_alone():
    own = json.loads(json.dumps(OLD))
    own['form']['sections'][0]['columns'].append({'field': 'phone', 'label': 'Phone'})
    assert _change().with_unapplied(own) == own


def test_the_seed_and_the_bundles_ship_the_same_report():
    for bundle in ('init-bundle.json', 'demo-bundle.json'):
        data = json.loads((BACKEND / bundle).read_text())
        report = next(r for r in data.get('reports') or data['data']['core.Report'] if r['name'] == 'Aging Report')
        table = next(s for s in report['config']['form']['sections'] if s['type'] == 'data_table')
        assert table == next(s for s in REPORT_LAYOUTS[410]['sections'] if s['type'] == 'data_table'), bundle
        assert _change().with_unapplied(report['config']) == report['config']

