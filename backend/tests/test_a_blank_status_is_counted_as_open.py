"""A document with no status is an ordinary open document, so every figure of open documents counts it (Bill, Q828).

Each figure is asked with one document of the status under test: blank ones (null, empty, spaces) count as a
released one does, and the closed ones stay out as before.
"""
from datetime import date
from decimal import Decimal

import pytest

from apps.accounts.models import Ledger
from apps.accounts.services.aged_payables import aged_payables_report
from apps.accounts.services.aged_receivables import aged_receivables_report
from apps.accounts.services.collections_dashboard import _get_dso_current
from apps.accounts.services.forecast import cash_flow_forecast
from apps.accounts.services.ledger_balance import update_org_balances
from apps.orgs.models import Customer, Vendor
from apps.products.services.inventory.inventory_velocity import get_inventory_velocity
from apps.transactions.models import Invoice, InvoiceLine, Order, Purchase, Quote
from apps.transactions.services.validate_status import GONE, OPEN, TERMINAL
from tests.test_statement_prints import receivables_settings  # noqa: F401  (autouse)

pytestmark = pytest.mark.django_db

BLANK = (None, '', '  ')
TOTALS = {'total': 70, 'balance': 70, 'cost': 70}
#: (status, what the figure is with one 70.00 document of it)
CASES = [(s, 70.0) for s in (*BLANK, 'released')] + [(s, 0.0) for s in ('complete', 'canceled', 'void')]


def _make(model, status, **values):
    """One document whose stored status is exactly ``status``, whatever a save would make of it."""
    row = model.objects.create(status='released', **values)
    model.objects.filter(pk=row.pk).update(status=status, totals=TOTALS)
    return row


def _owed(source, model_name, org):
    Ledger.objects.create(model_name=model_name, parent_id=900_001, source=source, ida='L-1', org_id=org.pk,
                          value_original=Decimal('10'), value_available=Decimal('10'))


def test_no_closed_status_is_an_open_one():
    assert not set(OPEN) & (TERMINAL | set(GONE))


@pytest.mark.parametrize('status, figure', CASES)
def test_a_customers_open_orders_and_exposure(status, figure):
    buyer = Customer.objects.create(company='Ann')
    _make(Order, status, customer_id=buyer.pk)
    buyer.refresh_from_db()
    update_org_balances(buyer)
    balances = buyer.financial['customer']['balances']
    assert (balances['open_orders'], balances['total_exposure']) == (figure, figure)


@pytest.mark.parametrize('status, figure', CASES)
def test_open_orders_on_the_aged_receivables(status, figure):
    buyer = Customer.objects.create(company='Ann')
    _owed('AR', 'invoice', buyer)
    _make(Order, status, customer_id=buyer.pk)
    row, = aged_receivables_report(date(2026, 12, 28))['customers']
    assert (row['open_orders'], row['summary']) == (figure, figure + 10)


@pytest.mark.parametrize('status, figure', CASES)
def test_open_purchases_on_the_aged_payables(status, figure):
    mill = Vendor.objects.create(company='Mill')
    _owed('AP', 'receipt', mill)
    _make(Purchase, status, vendor_id=mill.pk)
    row, = aged_payables_report(date(2026, 12, 28))['vendors']
    assert row['open_purchases'] == figure


@pytest.mark.parametrize('status, figure', CASES)
def test_the_cash_forecast(status, figure):
    _make(Order, status), _make(Purchase, status), _make(Quote, status, probability=1)
    months = cash_flow_forecast(6, date(2026, 11, 5))['months']
    assert sum(m['inflows']['committed'] for m in months) == figure
    assert sum(m['outflows']['purchases'] for m in months) == figure
    assert sum(m['inflows']['pipeline'] for m in months) == figure


@pytest.mark.parametrize('status, figure', CASES)
def test_the_money_committed_to_open_purchases(status, figure):
    _make(Purchase, status)
    out = get_inventory_velocity()['po_exposure']
    assert (out['total_value'], out['open_po_count']) == (figure, 1 if figure else 0)


@pytest.mark.parametrize('status, figure', [(s, 70.0) for s in (*BLANK, 'released', 'complete')]
                         + [(s, 0.0) for s in ('planned', 'canceled', 'void')])
def test_the_credit_sales_behind_days_sales_outstanding(status, figure):
    _make(Invoice, status, invoice_type='invoice')
    assert _get_dso_current()['credit_sales_90d'] == figure


def test_a_no_journal_invoice_is_in_both_halves_of_days_sales_outstanding():
    """It is held out of the GL and nothing else (Q823): the customer owes it, so it was sold."""
    buyer = Customer.objects.create(company='Held Out')
    for status in ('released', 'no-journal'):
        invoice = Invoice.objects.create(customer_id=buyer.pk, invoice_type='invoice', terms='N30', status=status,
                                         finance={'sales_tax_rate': 0})
        InvoiceLine.objects.create(invoice=invoice, item={'description': 'Work'}, quantity={'active': 1}, price={'unit': 70})
    buyer.refresh_from_db()
    update_org_balances(buyer)
    said = _get_dso_current()
    assert (said['total_ar'], said['credit_sales_90d'], said['dso']) == (140.0, 140.0, 90.0)
