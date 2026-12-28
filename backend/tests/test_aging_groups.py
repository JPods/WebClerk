"""One rule says how late a document is, and receivables hold only what customers owe
(Bill's lead, 2026-12-20). Five copies of the rule put day 30 in the 31-60 group.
"""
import datetime
from decimal import Decimal

import pytest

from apps.accounts.models import Ledger
from apps.accounts.services.aged_payables import aged_payables_report
from apps.accounts.services.aged_receivables import aged_receivables_report
from apps.accounts.services.aging import age_group
from apps.accounts.services.ledger_balance import calculate_aging_buckets, update_org_balances
from apps.accounts.services.period_close import aging_at
from apps.core.views.manage_view import _get_receivable_aging
from apps.orgs.models import OrgBase
from apps.transactions.models import Cash
from tests.test_settlement_from_journal import _customer

from tests.test_statement_prints import receivables_settings  # noqa: F401  (autouse)

pytestmark = pytest.mark.django_db
TODAY = datetime.date(2026, 12, 20)
NOW = 4_102_444_800_000          # every document counts: these tests are about the groups
GROUPS = {-31: 'future', -30: 'current', 0: 'current', 1: 'period_1', 30: 'period_1', 31: 'period_2',
          60: 'period_2', 61: 'period_3', 90: 'period_3', 91: 'period_3', None: 'current'}


def _row(org, days, value='10.00', source='AR', model_name='invoice'):
    due = None if days is None else datetime.datetime.combine(
        TODAY - datetime.timedelta(days=days), datetime.time(12), tzinfo=datetime.timezone.utc)
    return Ledger.objects.create(org_id=org.pk, source=source, model_name=model_name, parent_id=1, dt_due=due,
                                 value_original=Decimal(value), value_available=Decimal(value))


def _mine(rows, org, key='id'):
    return next((r for r in rows if r[key] == org.pk), None)


@pytest.mark.parametrize('days,group', GROUPS.items())
def test_every_report_puts_a_day_in_the_same_group(days, group):
    assert age_group(days) == group
    buyer, seller = _customer('Ager'), OrgBase.objects.create(company='Seller', org_type='vendor', is_active=True)
    _row(buyer, days)
    _row(seller, days, source='AP', model_name='receipt')
    assert _mine(aged_receivables_report(TODAY)['customers'], buyer)['aging'][group] == 10.0
    assert _mine(aged_payables_report(TODAY)['vendors'], seller)['aging'][group] == 10.0
    assert calculate_aging_buckets(buyer.pk, TODAY)[group] == Decimal('10.00')
    assert _mine(_get_receivable_aging({'as_of_date': TODAY.isoformat()})['rows'], buyer, 'org_id')[group] == 10.0


def _stored(org):
    org.refresh_from_db()
    role = org.financial[org.org_type]
    return {**role['aging'], 'current': role['balances']['current'], 'due': role['balances']['due']}


@pytest.mark.parametrize('days,group', GROUPS.items())
def test_the_close_ages_by_the_same_groups_and_leaves_live_aging_alone(days, group):
    buyer, seller = _customer('Closer'), OrgBase.objects.create(company='Paid At Close', org_type='vendor')
    _row(buyer, days)
    _row(seller, days, source='AP', model_name='receipt')
    for source, org in (('AR', buyer), ('AP', seller)):
        org.refresh_from_db()
        live = org.financial
        mine = _mine(aging_at(source, TODAY.isoformat(), NOW)['orgs'], org)
        assert {k: v for k, v in mine.items() if k in GROUPS.values() and v} == {group: 10.0} and mine['total'] == 10.0
        org.refresh_from_db()
        assert org.financial == live


def test_a_close_dated_today_ages_as_a_save_does():
    buyer = _customer('Same Either Way')
    for days in (-45, -3, 12, 47, 75, 200):
        _row(buyer, days, value=str(100 + days))
    _row(buyer, None, '-40.00', model_name='cash')    # unapplied cash is shown apart
    update_org_balances(buyer)
    saved, mine = _stored(buyer), _mine(aging_at('AR', datetime.date.today().isoformat(), NOW)['orgs'], buyer)
    assert {k: mine[k] for k in ('future', 'period_1', 'period_2', 'period_3')} == {
        k: saved[k] for k in ('future', 'period_1', 'period_2', 'period_3')}
    assert (mine['current'] + mine['future'], mine['total']) == (saved['current'], saved['due'])


def test_a_customer_with_only_unapplied_cash_owes_nothing():
    buyer = _customer('Paid Ahead')
    Cash.objects.create(amount=Decimal('20.00'), customer_id=buyer.pk)
    assert _stored(buyer)['due'] == 0.0
    assert buyer.financial['customer']['deposits']['unapplied'] == 20.0
    assert _mine(aging_at('AR', datetime.date.today().isoformat(), NOW)['orgs'], buyer) is None


def test_receivables_hold_no_payables_and_payables_no_receivables():
    both = OrgBase.objects.create(company='Both Ways', org_type='vendor', is_active=True)
    _row(both, 5, '100.00', source='AP', model_name='receipt')
    assert _mine(aged_receivables_report(TODAY)['customers'], both) is None
    _row(both, 5, '7.00')
    owed = _mine(aged_receivables_report(TODAY)['customers'], both)
    owing = _mine(aged_payables_report(TODAY)['vendors'], both)
    assert (owed['balance_due'], owing['balance_due']) == (7.0, 100.0)


def test_an_unapplied_payment_is_a_credit_and_never_late():
    buyer = _customer('Credit Holder')
    _row(buyer, 45, '50.00')
    Cash.objects.create(amount=Decimal('20.00'), customer_id=buyer.pk)
    mine = _mine(aged_receivables_report(TODAY)['customers'], buyer)
    assert mine['aging'] == {'future': 0.0, 'current': 0.0, 'period_1': 0.0, 'period_2': 50.0, 'period_3': 0.0,
                             'credits': -20.0}
    assert mine['balance_due'] == 30.0 == sum(mine['aging'].values())
    row = _mine(_get_receivable_aging({'as_of_date': TODAY.isoformat()})['rows'], buyer, 'org_id')
    assert (row['org_name'], row['credits'], row['total'], row['count']) == ('Credit Holder', -20.0, 30.0, 2)


def test_the_dashboards_accounts_payable_is_what_we_owe_not_what_we_ordered():
    """L8b-031: it totalled open purchase orders and aged them by the day they were made."""
    from apps.accounts.services.aging import GROUPS as AGED
    from apps.core.services.dashboard.dashboard_commerce import get_accounting_dashboard
    from apps.transactions.models import Purchase
    before = get_accounting_dashboard({'days': 30})['ap']
    seller = OrgBase.objects.create(company='Dashboard Seller', org_type='vendor', is_active=True)
    Purchase.objects.create(vendor_id=seller.pk, status='released', totals={'total': 500.0})
    assert get_accounting_dashboard({'days': 30})['ap'] == before, 'an order placed is not owed'
    _row(seller, 45, '70.00', source='AP', model_name='receipt')
    after = get_accounting_dashboard({'days': 30})['ap']
    assert after['open_total'] - before['open_total'] == 70.0 and after['open_count'] - before['open_count'] == 1
    report = aged_payables_report()['grand_totals']
    assert {g: after[g] for g in AGED} == {g: report[g] for g in AGED}
