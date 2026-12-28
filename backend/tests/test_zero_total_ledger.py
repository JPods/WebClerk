"""A document whose total falls to zero keeps no ledger row for what it used to ask (2026-12-20).

A ledger row is an echo of its document (Bill), and a document of total 0 has none (Bill,
2026-09-26, expected_ledger_rows) unless money is settled on it: then it has one, holding that
money as the customer's or the vendor's credit (Bill, 2026-12-20, Q416). Found when an invoice's last line was removed: its 77.00 row
stayed, and the customer still owed it, until the invoice itself was deleted.
"""
from decimal import Decimal
from unittest import mock

import pytest

from apps.accounts.models import Ledger
from apps.accounts.services import ledger_balance, terms_ledger
from apps.core.services.door import Actor
from apps.core.services.save import save_record
from apps.orgs.models import Customer, OrgBase, Vendor
from apps.transactions.models import Cash, Invoice, InvoiceLine, Receipt, ReceiptLine

pytestmark = pytest.mark.django_db


def _rows(doc):
    return [(float(o), float(a)) for o, a in Ledger.objects
            .filter(model_name=doc._meta.model_name, parent_id=doc.pk).order_by('dt_due', 'pk')
            .values_list('value_original', 'value_available')]


def _invoice(total=77.0, terms='N30'):
    customer = Customer.objects.create(company='Zero Co')
    invoice = Invoice.objects.create(customer_id=customer.pk, terms=terms)
    InvoiceLine.objects.create(invoice=invoice, item={'description': 'Work'}, quantity={'active': 1},
                               price={'unit': total})
    invoice.refresh_from_db()
    return invoice


def _receipt(total=25.0):
    vendor = Vendor.objects.create(company='Zero Vendor')
    receipt = Receipt.objects.create(vendor_id=vendor.pk, terms='N30')
    ReceiptLine.objects.create(receipt=receipt, item={'description': 'Freight'}, quantity={'active': 1},
                               cost={'unit': total})
    receipt.refresh_from_db()
    return receipt


def _remove_lines(doc, how='door'):
    if how == 'door':
        save_record(Actor.system(), {'model_name': doc._meta.model_name, 'id': doc.pk, 'lines': [
            {'id': line.pk, '_delete': True} for line in doc.lines.all()]})
    else:
        for line in doc.lines.all():
            line.delete()
    doc.refresh_from_db()
    assert not doc.lines.exists() and float((doc.totals or {}).get('total') or 0) == 0


def _due(doc, field):
    return OrgBase.objects.get(pk=getattr(doc, field)).financial


@pytest.mark.parametrize('how', ['door', 'model'])
def test_removing_an_invoices_last_line_takes_its_ledger_row(how):
    invoice = _invoice()
    assert _rows(invoice) == [(77.0, 77.0)]
    _remove_lines(invoice, how)
    assert _rows(invoice) == []
    financial = _due(invoice, 'customer_id')
    assert financial['customer']['balances']['due'] == 0
    assert financial['summary']['in_step'] is True


def test_every_instalment_goes():
    from apps.accounts.models import Term
    Term.objects.create(ida='Z3', name='Three', period_count=3, days_in_period=30, is_active=True)
    invoice = _invoice(terms='Z3')
    assert len(_rows(invoice)) == 3
    _remove_lines(invoice)
    assert _rows(invoice) == []


def test_a_line_put_back_brings_the_row_back():
    invoice = _invoice()
    _remove_lines(invoice)
    InvoiceLine.objects.create(invoice=invoice, item={'description': 'Work'}, quantity={'active': 1},
                               price={'unit': 30.0})
    assert _rows(invoice) == [(30.0, 30.0)]


def test_a_receipt_whose_total_falls_to_zero_keeps_no_row():
    """A received line cannot be removed; its cost can fall to nothing."""
    receipt = _receipt()
    assert _rows(receipt) == [(25.0, 25.0)]
    line = receipt.lines.get()
    save_record(Actor.system(), {'model_name': 'receipt', 'id': receipt.pk, 'lines': [
        {'id': line.pk, 'cost': {**line.cost, 'unit': 0}, '_dirty': True}]})
    receipt.refresh_from_db()
    assert receipt.totals['total'] == 0 and _rows(receipt) == []
    assert _due(receipt, 'vendor_id')['vendor']['balances']['due'] == 0


def test_an_invoices_ledger_that_cannot_be_rebuilt_is_left_as_it_was():
    invoice = _invoice()
    before = _rows(invoice)
    with mock.patch.object(terms_ledger, 'create_ledger_records', side_effect=RuntimeError('no')):
        with pytest.raises(RuntimeError):
            ledger_balance.on_invoice_save(invoice)
    assert _rows(invoice) == before


def test_an_invoices_cash_rows_are_not_its_own():
    """A cash row also carries the invoice's id; it belongs to the cash."""
    invoice = _invoice()
    cash = Cash.objects.create(customer_id=invoice.customer_id, invoice=invoice, amount=Decimal('10.00'),
                               available=Decimal('10.00'), method='check', status='complete')
    _remove_lines(invoice)
    assert _rows(invoice) == [] and _rows(cash) == [(-10.0, -10.0)]


def _paid_invoice(applied, terms='N30'):
    from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice
    invoice = _invoice(terms=terms)
    cash = Cash.objects.create(customer_id=invoice.customer_id, amount=Decimal('100.00'),
                               available=Decimal('100.00'), method='check', status='complete')
    apply_cash_to_invoice(cash.pk, invoice.pk, Decimal(applied))
    invoice.refresh_from_db()
    return invoice, cash


def _paid_receipt(applied, total=25.0):
    from apps.transactions.services.cash.cash_pending_receipt import apply_cash_to_receipt
    receipt = _receipt(total)
    cash = Cash.objects.create(type='cash-out', vendor_id=receipt.vendor_id, amount=Decimal('100.00'),
                               available=Decimal('100.00'), method='check', status='complete')
    apply_cash_to_receipt(cash.pk, receipt.pk, Decimal(applied))
    receipt.refresh_from_db()
    return receipt, cash


def _cost(receipt, unit):
    line = receipt.lines.get()
    save_record(Actor.system(), {'model_name': 'receipt', 'id': receipt.pk, 'lines': [
        {'id': line.pk, 'cost': {**line.cost, 'unit': unit}, '_dirty': True}]})
    receipt.refresh_from_db()


def _checked(doc, field):
    """The ledger agrees with its document: the org's summary and the balance checker both say so."""
    from apps.core.services.balance_checker import check_ledger_rows
    assert _due(doc, field)['summary']['in_step'] is True
    assert check_ledger_rows(getattr(doc, field)) == []


@pytest.mark.parametrize('terms', ['N30', 'Z3'])
@pytest.mark.parametrize('applied', [50, 77])
def test_an_emptied_invoice_holds_its_money_as_one_credit_row(applied, terms):
    from apps.accounts.models import Term
    Term.objects.create(ida='Z3', name='Three', period_count=3, days_in_period=30, is_active=True)
    invoice, cash = _paid_invoice(applied, terms)
    _remove_lines(invoice)
    assert invoice.totals['balance'] == -applied
    assert _rows(invoice) == [(0.0, -float(applied))]
    assert _rows(cash) == [(-100.0, -(100.0 - applied))]
    _checked(invoice, 'customer_id')


def test_saved_again_the_credit_row_is_the_same():
    invoice, _ = _paid_invoice(50)
    _remove_lines(invoice)
    before = _due(invoice, 'customer_id')['customer']['balances']
    for _ in range(2):
        save_record(Actor.system(), {'model_name': 'invoice', 'id': invoice.pk, 'terms': 'N30'})
        ledger_balance.on_invoice_save(Invoice.objects.get(pk=invoice.pk))
        assert _rows(invoice) == [(0.0, -50.0)]
    assert _due(invoice, 'customer_id')['customer']['balances'] == before


def test_a_line_put_back_on_a_credited_invoice():
    invoice, _ = _paid_invoice(50)
    _remove_lines(invoice)
    InvoiceLine.objects.create(invoice=invoice, item={'description': 'Work'}, quantity={'active': 1},
                               price={'unit': 60.0})
    assert _rows(invoice) == [(60.0, 10.0)]
    _checked(invoice, 'customer_id')


def test_money_taken_back_off_an_emptied_invoice_takes_the_row():
    """The credit goes back to the customer's cash: the invoice asks nothing and holds nothing."""
    from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice
    invoice, cash = _paid_invoice(50)
    _remove_lines(invoice)
    apply_cash_to_invoice(cash.pk, invoice.pk, Decimal('-50'))
    assert _rows(invoice) == [] and _rows(cash) == [(-100.0, -100.0)]
    _checked(invoice, 'customer_id')


def test_an_adjustment_counts_as_money_settled():
    invoice = _invoice()
    Invoice.objects.filter(pk=invoice.pk).update(totals={**invoice.totals, 'total': 0, 'adjusted': 5, 'balance': -5})
    terms_ledger.apply_terms_for_invoice(Invoice.objects.get(pk=invoice.pk), replace=True)
    assert _rows(invoice) == [(0.0, -5.0)]


def test_rebuilding_the_org_gives_the_same_row():
    invoice, _ = _paid_invoice(50)
    _remove_lines(invoice)
    ledger_balance.rebuild_org_ledgers(Customer.objects.get(pk=invoice.customer_id))
    assert _rows(invoice) == [(0.0, -50.0)]


@pytest.mark.parametrize('applied', [10, 25])
def test_a_paid_receipt_at_zero_holds_its_money_as_the_vendors_credit(applied):
    receipt, _ = _paid_receipt(applied)
    _cost(receipt, 0)
    assert receipt.totals['balance'] == -applied
    for _ in range(2):
        assert _rows(receipt) == [(0.0, -float(applied))]
        _checked(receipt, 'vendor_id')
        ledger_balance.on_receipt_save(Receipt.objects.get(pk=receipt.pk))
    _cost(receipt, 25)
    assert _rows(receipt) == [(25.0, 25.0 - applied)]


def test_money_taken_back_off_a_zero_receipt_takes_the_row():
    from apps.transactions.services.cash.cash_pending_receipt import apply_cash_to_receipt
    receipt, cash = _paid_receipt(10)
    _cost(receipt, 0)
    apply_cash_to_receipt(cash.pk, receipt.pk, Decimal('-10'))
    assert _rows(receipt) == []
