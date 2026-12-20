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
from apps.accounts.services.ledger_balance import calculate_aging_buckets
from apps.accounts.services.period_close import _compute_aging_for_source
from apps.core.views.manage_view import _get_receivable_aging
from apps.orgs.models import OrgBase
from apps.transactions.models import Cash
from tests.test_settlement_from_journal import _customer

from tests.test_statement_prints import receivables_settings  # noqa: F401  (autouse)

pytestmark = pytest.mark.django_db
TODAY = datetime.date(2026, 12, 20)
GROUPS = {-31: 'future', -30: 'current', 0: 'current', 1: 'period_1', 30: 'period_1', 31: 'period_2',
          60: 'period_2', 61: 'period_3', 90: 'period_3', 91: 'period_3', None: 'current'}
CLOSE = {0: 'current', 30: 'current', 31: 'past_30', 60: 'past_30', 61: 'past_60', 90: 'past_60', 91: 'past_90'}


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


@pytest.mark.parametrize('days,group', CLOSE.items())
def test_the_period_close_turns_on_the_same_days(days, group):
    buyer = _customer('Closer')
    _row(buyer, days)
    _compute_aging_for_source('AR', TODAY)
    buyer.refresh_from_db()
    assert buyer.financial['customer']['aging'][group] == 10.0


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
