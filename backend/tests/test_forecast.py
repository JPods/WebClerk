"""The cash forecast starts at this month and spends what the budget says; budget against actual adds
every entry of an account (L2c-044, L2c-045, L2c-046)."""
from datetime import date

import pytest

from apps.accounts.models import Budget, GlJournal, Term
from apps.accounts.services.forecast import _epoch_ms, budget_vs_actual, cash_flow_forecast
from apps.transactions.models import Order

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]

TODAY = date(2026, 11, 5)


@pytest.fixture
def accounts(chart_of_accounts):
    """{word: account} of the standard chart: a cost, a liability, an asset and a contra-asset."""
    from apps.accounts.models import GlAccount
    contra = (GlAccount.objects.filter(type='contra-asset').first()
              or GlAccount.objects.create(ida='1790-accumulated_wear', name='Wear', type='contra-asset',
                                          category='fixed-assets'))
    return {'cost': chart_of_accounts['default_expense'], 'owed': chart_of_accounts['accounts_payable'],
            'asset': chart_of_accounts['undeposited_funds'], 'contra': contra.ida}


def _entry(amount, debit, credit, period='2026-11', month=11):
    return Budget.objects.create(period=period, account_debit=debit, account_credit=credit, debit=amount,
                                 credit=amount, description='Rent', dt_period_start=_epoch_ms(date(2026, month, 1)),
                                 dt_period_end=_epoch_ms(date(2026, month, 30)))


def test_what_falls_due_this_month_is_in_the_forecast():
    for ida, days in (('NOW', 0), ('N15', 15), ('N45', 45)):
        Term.objects.create(ida=ida, name=ida, period_count=1, days_due=days)
        Order.objects.create(status='released', terms=ida, totals={'total': 100 + days, 'balance': 100 + days})
    out = cash_flow_forecast(3, TODAY)
    assert {m['period']: m['inflows']['committed'] for m in out['months']} == {
        '2026-11': 215.0, '2026-12': 145.0, '2027-01': 0.0}
    assert out['summary']['total_inflow'] == 360.0


def test_a_balanced_budget_entry_is_spent(accounts):
    _entry(3000, accounts['cost'], accounts['owed'])
    _entry(500, accounts['cost'], accounts['owed'])
    _entry(700, accounts['cost'], accounts['contra'])       # depreciation: no money leaves
    _entry(900, accounts['asset'], accounts['owed'])        # a loan: no cost
    month = cash_flow_forecast(1, TODAY)['months'][0]
    assert month['outflows']['budget']['outflow'] == month['outflows']['total'] == 3500.0
    assert month['outflows']['budget']['net'] == 0.0 and month['net'] == -3500.0
    assert month['budget_detail'][accounts['cost']]['debit'] == 4200.0


def test_budget_against_actual_adds_the_accounts_entries(accounts):
    _entry(3000, accounts['cost'], accounts['owed'])
    _entry(500, accounts['cost'], accounts['owed'])
    for side, account in (('debit', accounts['cost']), ('credit', accounts['owed'])):
        GlJournal.objects.create(ida='x', account=account, dt_document=_epoch_ms(date(2026, 11, 9)), **{side: 3600})
    rows = {r['account']: r for r in budget_vs_actual('2026-11')['accounts']}
    assert (rows[accounts['cost']]['budget_debit'], rows[accounts['cost']]['variance_debit']) == (3500.0, 100.0)
    assert (rows[accounts['owed']]['budget_credit'], rows[accounts['owed']]['variance_credit']) == (3500.0, 100.0)
    assert rows[accounts['cost']]['budget_credit'] == 0.0
