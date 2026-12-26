"""Fix #2: a document's received / paid / balance come from its applications.

Fable L2 H-1: ``compute_totals`` carried received forward from the stored totals, so a stored
number that went wrong stayed wrong (wc_demo invoices 75, 96–101: 734.00 applied, received 0.00),
and no check compared it with the journal. Bill, 2026-09-25/26: cash.available is the driving
value; received is Σ applications, no exceptions.
"""
from decimal import Decimal
from types import SimpleNamespace

import pytest

from apps.core.services.door import Actor

from apps.core.models.pending import Pending
from apps.core.services.balance_checker import (
    check_document_settlement, check_orphan_applications)
from apps.orgs.models import OrgBase
from apps.transactions.models import Cash, Invoice, InvoiceLine
from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice
from apps.transactions.services.pricing.totals_compute import compute_totals, recalculate_totals

pytestmark = pytest.mark.django_db


def _customer(name='Journal Buyer'):
    return OrgBase.objects.create(company=name, org_type='customer', is_active=True)


def _invoice(customer, unit=100.00):
    inv = Invoice.objects.create(customer_id=customer.pk, finance={"sales_tax_rate": 0})
    InvoiceLine.objects.create(invoice=inv, quantity={"active": 1},
                               price={"unit": unit, "precision": 2}, cost={"unit": 0})
    recalculate_totals(inv.pk, 'invoice')
    inv.refresh_from_db()
    return inv


def _pay(inv, customer, amount):
    cash = Cash.objects.create(amount=Decimal(amount), customer_id=customer.pk)
    apply_cash_to_invoice(cash.pk, inv.pk, Decimal(amount), acted_by=1)
    inv.refresh_from_db()
    return cash


def _checks(inv):
    return {f['check'] for f in check_document_settlement() if f['record_id'] == inv.pk}


def test_a_recalculation_reads_received_from_the_applications_not_the_stored_totals():
    buyer = _customer()
    inv = _invoice(buyer, 100.00)
    _pay(inv, buyer, '40.00')
    assert inv.totals['received'] == 40.0

    # The drift wc_demo carries: the stored number rewritten to 0 with the application intact.
    Invoice.objects.filter(pk=inv.pk).update(totals={**inv.totals, 'received': 0.0, 'balance': 100.0})
    inv.refresh_from_db()
    assert 'invoice.received' in _checks(inv), 'the check sees the stored number disagree'

    recalculate_totals(inv.pk, 'invoice')
    inv.refresh_from_db()
    assert inv.totals['received'] == 40.0
    assert inv.totals['balance'] == 60.0
    assert inv.totals['cash_state'] == 'partial'
    assert not _checks(inv), 'journal and stored agree again'


def test_the_repair_re_spreads_the_ledger_echo():
    """Fable: recalculate_totals rebuilt the ledger only when total changed, so repairing
    received left ledger.value_available at the old spread and the org check went red."""
    from apps.accounts.models import Ledger
    buyer = _customer('Echo Buyer')
    inv = _invoice(buyer, 100.00)
    _pay(inv, buyer, '25.00')
    Invoice.objects.filter(pk=inv.pk).update(totals={**inv.totals, 'received': 0.0, 'balance': 100.0})
    Ledger.objects.filter(invoice_id=inv.pk, model_name='invoice').update(value_available=100.0)

    recalculate_totals(inv.pk, 'invoice')
    echo = sum(Decimal(str(v)) for v in Ledger.objects.filter(
        invoice_id=inv.pk, model_name='invoice').values_list('value_available', flat=True))
    assert Ledger.objects.filter(invoice_id=inv.pk, model_name='invoice').exists()
    assert echo == Decimal('75.00'), 'Σ ledger rows = the invoice balance'


def test_a_new_header_has_nothing_settled_and_asks_no_journal(django_assert_num_queries):
    header = SimpleNamespace(totals={'received': 999}, finance={}, customer_id=None)
    with django_assert_num_queries(0):
        received_adjusted = __import__(
            'apps.transactions.services.pricing.totals_compute',
            fromlist=['_settlement'])._settlement(header, 'invoice')
    assert received_adjusted == (Decimal(0), Decimal(0), Decimal(0))


def test_an_adjustment_lands_in_adjusted_not_received():
    buyer = _customer('Adjusted Buyer')
    inv = _invoice(buyer, 100.00)
    cash = Cash.objects.create(amount=Decimal('90.00'), customer_id=buyer.pk)
    apply_cash_to_invoice(cash.pk, inv.pk, Decimal('90.00'))
    disc = Cash.objects.create(amount=Decimal('10.00'), customer_id=buyer.pk, method='discount')
    apply_cash_to_invoice(disc.pk, inv.pk, Decimal('10.00'), acted_by=1)
    recalculate_totals(inv.pk, 'invoice')
    inv.refresh_from_db()
    assert inv.totals['received'] == 90.0
    assert inv.totals['adjusted'] == 10.0
    assert inv.totals['balance'] == 0.0


def test_an_application_pointing_at_a_deleted_invoice_is_an_orphan():
    buyer = _customer('Orphan Buyer')
    inv = _invoice(buyer, 50.00)
    _pay(inv, buyer, '50.00')
    pending = Pending.objects.get(purpose='cash-application', changes__invoice_id=inv.pk)
    # The door refuses to delete an invoice with money applied (as it should); the wc_demo
    # orphans came from a raw purge. Point the application at an invoice that does not exist.
    gone = Invoice.objects.order_by('-pk').values_list('pk', flat=True).first() + 1000
    Pending.objects.filter(pk=pending.pk).update(changes={**pending.changes, 'invoice_id': gone})
    orphans = [f for f in check_orphan_applications() if f['record_id'] == pending.pk]
    assert orphans and 'invoice' in orphans[0]['message']


def _applied_row(cash_id, amount, **target):
    """A journal row as it stands once applied, for a cash or document already gone."""
    return Pending.objects.create(
        model_name='cash', record_id=str(cash_id), purpose='cash-application', dt_processed=1,
        changes={'cash_id': cash_id, 'amount': amount, 'state': 'applied', **target})


def _reported():
    """{pending id: message} of every orphan the check reports."""
    return {f['record_id']: f['message'] for f in check_orphan_applications()}


def test_a_payment_deleted_the_normal_way_leaves_no_finding():
    """Bill, Q718: the application and its reversal net to zero, so they are settled history."""
    from apps.core.services.balance_checker import check_balances
    buyer = _customer('Deleted Payment Buyer')
    inv = _invoice(buyer, 55.00)
    cash = _pay(inv, buyer, '55.00')
    cash_id = cash.pk
    cash.delete()
    rows = Pending.objects.filter(purpose='cash-application', changes__cash_id=cash_id)
    assert sorted(p.changes['amount'] for p in rows) == [-55.0, 55.0], 'the journal keeps both rows'
    assert _reported() == {}
    result = check_balances(scope=('cash', 'pending'))
    assert result['balanced'], result['findings']

    inv.refresh_from_db()
    inv.delete()                                     # and with the invoice gone too
    assert _reported() == {}


def test_partial_reversals_that_add_up_to_the_application_are_settled():
    gone = 10 ** 9
    for amount in (100.0, -33.33, -33.33, -33.34):
        _applied_row(gone, amount, invoice_id=gone)
    assert _reported() == {}


def test_an_application_never_reversed_to_a_deleted_cash_is_reported_with_what_to_do():
    inv = _invoice(_customer('Unpaired Buyer'), 50.00)
    row = _applied_row(10 ** 9, 50.0, invoice_id=inv.pk)
    message = _reported()[row.pk]
    assert 'cash 1000000000' in message
    assert '50.00 is still applied' in message and 'unapply' in message


def test_a_reversal_short_by_a_cent_is_reported():
    gone = 10 ** 9
    rows = [_applied_row(gone, 20.0, invoice_id=gone), _applied_row(gone, -19.99, invoice_id=gone)]
    reported = _reported()
    assert set(reported) == {p.pk for p in rows}
    assert all('0.01 is still applied' in m for m in reported.values())


def test_apply_reverse_and_apply_again_to_a_deleted_cash_is_reported():
    buyer = _customer('Applied Again Buyer')
    inv = _invoice(buyer, 30.00)
    cash = _pay(inv, buyer, '30.00')
    cash_id = cash.pk
    cash.delete()
    again = _applied_row(cash_id, 30.0, invoice_id=inv.pk)
    reported = _reported()
    assert len(reported) == 3 and again.pk in reported
    assert all('30.00 is still applied' in m for m in reported.values())


def test_amounts_that_cancel_across_two_documents_are_not_settled():
    """One deleted cash, +40 on one invoice and -40 on another: each invoice is still wrong."""
    buyer = _customer('Two Invoice Buyer')
    first, second = _invoice(buyer, 40.00), _invoice(buyer, 40.00)
    rows = [_applied_row(10 ** 9, 40.0, invoice_id=first.pk),
            _applied_row(10 ** 9, -40.0, invoice_id=second.pk)]
    reported = _reported()
    assert set(reported) == {p.pk for p in rows}
    assert '40.00 is still applied' in reported[rows[0].pk]
    assert '-40.00 is still applied' in reported[rows[1].pk]


def test_an_orphan_with_no_readable_amount_is_still_reported():
    """No applier writes one, so a zero that comes from it proves nothing."""
    row = _applied_row(10 ** 9, None, invoice_id=10 ** 9)
    assert 'no readable amount' in _reported()[row.pk]


def test_compute_totals_accepts_a_header_without_a_pk():
    """Unit callers pass SimpleNamespace headers (Fable)."""
    header = SimpleNamespace(totals={}, finance={"sales_tax_rate": 0}, customer_id=None,
                             allocations=None)
    compute_totals(header, [], 'invoice')


def test_month_end_reports_real_sales_purchases_and_cash():
    """period_close summed a removed Invoice.total (and a Cash.total that never was) under
    except: every close reported 0 with 0 counts."""
    import time
    from apps.accounts.services.period_close import period_summary
    buyer = _customer('Month Buyer')
    a, b = _invoice(buyer, 30.00), _invoice(buyer, 70.00)
    Cash.objects.create(amount=Decimal('12.50'), customer_id=buyer.pk)
    Cash.objects.create(amount=Decimal('3.00'), customer_id=buyer.pk, method='write-off')   # not cash in
    summary = period_summary({'dt_start': 0, 'dt_through': int(time.time() * 1000)})
    assert summary['invoice_count'] >= 2
    assert Decimal(str(summary['total_sales'])) >= Decimal('100.00')
    assert summary['cash_count'] >= 2
    assert summary['adjustments'].get('write-off') == 3.0, 'a write-off is reported on its own line'
    assert Decimal(str(summary['total_cash_entries'])) >= Decimal('9.50'), 'and counts as negative cash received'





def test_ledger_rows_match_the_terms_instalments_open_or_paid():
    """Bill, 2026-09-26: rows per document = instalments of its terms; Σ rows = balance."""
    from apps.accounts.models import Ledger, Term
    from apps.core.services.balance_checker import check_ledger_rows
    Term.objects.create(ida='3Pay30Days', name='3 payments', period_count=3, days_in_period=30,
                        days_due=0, is_active=True)
    buyer = _customer('Instalment Buyer')
    inv = Invoice.objects.create(customer_id=buyer.pk, finance={"sales_tax_rate": 0}, terms='3Pay30Days')
    InvoiceLine.objects.create(invoice=inv, quantity={"active": 1},
                               price={"unit": 90.00, "precision": 2}, cost={"unit": 0})
    recalculate_totals(inv.pk, 'invoice')
    rows = Ledger.objects.filter(invoice_id=inv.pk, model_name='invoice')
    assert rows.count() == 3, 'one row per instalment'
    _pay(inv, buyer, '30.00')                 # the first instalment paid: its row stays, at 0
    mine = lambda: {f['check'] for f in check_ledger_rows(buyer.pk) if f['record_id'] == inv.pk}
    assert rows.count() == 3 and not mine()

    rows.order_by('-pk').first().delete()      # a lost row
    assert 'ledger.rows' in mine()


def test_a_vendor_statement_lists_its_open_bills_not_invoices():
    """Fable: a Vendor is an OrgBase, so the statement keyed it as a customer (AR for an AP party)."""
    from apps.core.services.render_report import _load_statement_data
    from apps.transactions.models import Receipt
    vendor = OrgBase.objects.create(company='Bill Vendor', org_type='vendor', is_active=True)
    bill = Receipt.objects.create(vendor_id=vendor.pk, totals={'total': 80.0, 'balance': 80.0})
    stray = Invoice.objects.create(customer_id=vendor.pk, totals={'total': 5.0, 'balance': 5.0})
    data = _load_statement_data(vendor.pk, Actor.system('test'))
    ids = {d.pk for d in data['invoices']}
    assert bill.pk in ids and not any(isinstance(d, Invoice) for d in data['invoices'])
