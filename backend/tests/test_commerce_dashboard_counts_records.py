"""The Commerce Dashboard's figures come from records (L8b-032, L8b-033): receivables from the ledger, as
the aged receivables report adds them, and purchases and work orders by the statuses they hold."""
import datetime

import pytest

from apps.accounts.services.aged_receivables import aged_receivables_report
from apps.core.services.dashboard.dashboard_commerce import (
    get_accounting_dashboard, get_inventory_summary, get_purchasing_dashboard)
from apps.orgs.models import OrgBase
from apps.transactions.models import Invoice, Purchase, PurchaseLine, Receipt, WorkOrder
from tests.test_aging_groups import _row
from tests.test_statement_prints import receivables_settings  # noqa: F401  (autouse)

pytestmark = pytest.mark.django_db
DAY_MS = 86_400_000
PARTS = ('future', 'current', 'period_1', 'period_2', 'period_3', 'credits')


def _seller():
    return OrgBase.objects.create(company='Dashboard Seller', org_type='vendor', is_active=True)


def test_receivables_are_the_ledger_s_not_a_sum_of_released_invoices():
    before = get_accounting_dashboard({})['ar']
    buyer = OrgBase.objects.create(company='Dashboard Buyer', org_type='customer', is_active=True)
    Invoice.objects.create(customer_id=buyer.pk, status='released', totals={'total': 500.0, 'balance': 500.0})
    held = aged_receivables_report()['grand_totals']
    _row(buyer, 45, '70.00')
    after = get_accounting_dashboard({})['ar']
    report = aged_receivables_report()['grand_totals']
    assert report['balance_due'] - held['balance_due'] == 70.0
    assert after['open_total'] == report['balance_due'] and {p: after[p] for p in PARTS} == {p: report[p] for p in PARTS}
    assert set(after) == {'open_count', 'open_total', *PARTS} and after['open_count'] > before['open_count']


def test_purchases_and_work_orders_are_counted_by_the_status_they_hold():
    seller = _seller()
    for status in ('planned', 'planned', 'released', ''):
        Purchase.objects.create(vendor_id=seller.pk, status=status)
    Receipt.objects.create(vendor_id=seller.pk)
    WorkOrder.objects.create(status='planned')
    out = get_purchasing_dashboard({'vendor_id': seller.pk})
    assert out['purchase_orders']['total'] == 4 == sum(r['count'] for r in out['purchase_orders']['by_status'])
    assert out['purchase_orders']['by_status'][0] == {'status': 'planned', 'count': 2}
    assert {'status': 'released', 'count': 1} in out['purchase_orders']['by_status']
    assert out['receipts'] == {'count': 1}
    assert any(r['status'] == 'planned' for r in out['workorders']['by_status'])


def test_a_stale_purchase_is_an_old_one_with_goods_still_to_come():
    seller = _seller()
    old = int(datetime.datetime.now(datetime.timezone.utc).timestamp() * 1000) - 40 * DAY_MS

    def purchase(remaining, status='released', made=old):
        p = Purchase.objects.create(vendor_id=seller.pk, status=status)
        line = PurchaseLine.objects.create(purchase=p, quantity={'active': 5})
        PurchaseLine.objects.filter(pk=line.pk).update(quantity={**line.quantity, 'remaining': remaining})
        Purchase.objects.filter(pk=p.pk).update(dt_created=made)
        return p.pk

    waiting = purchase(5)
    purchase(0), purchase(5, status='complete'), purchase(5, made=old + 35 * DAY_MS)
    out = get_purchasing_dashboard({'vendor_id': seller.pk})
    assert [s['po_id'] for s in out['stale_pos']] == [waiting] and out['stale_count'] == 1
    assert out['stale_pos'][0]['days_open'] == 40


def test_no_figure_is_a_constant():
    assert 'layers' not in get_purchasing_dashboard({}) and 'active_layers' not in get_inventory_summary({})


def test_the_counts_nothing_called_are_gone():
    """L8b-030: every count it gave was 0."""
    from apps.core.views.manage_view import _ACTION_DISPATCH
    assert 'get_dashboard_counts' not in _ACTION_DISPATCH
