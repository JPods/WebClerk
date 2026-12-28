"""A cash amount is positive and its type is the direction (Bill, Q540 and Q548; L2b-004, L2c-009)."""
import importlib
from decimal import Decimal

import pytest
from django.db import IntegrityError, connection, transaction

from apps.accounts.models import GlJournal, Ledger
from apps.accounts.services.journalize import journalize_cash
from apps.core.models import Setting
from apps.core.services.balance_checker import check_cash_available
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.core.services.verbs import run_command
from apps.orgs.models import Customer, Vendor
from apps.transactions.models import Cash, Invoice, InvoiceLine, Receipt, ReceiptLine

pytestmark = pytest.mark.django_db


def _save(**data):
    return Cash.objects.get(pk=save_record(Actor.system(), {'model_name': 'cash', 'method': 'check',
                                                            'status': 'complete', **data}).obj_id)


def test_a_payment_out_is_stored_positive_and_its_type_says_so():
    vendor = Vendor.objects.create(company='Fuel Stop')
    cash = _save(vendor=vendor.pk, type='cash-out', amount='60.00')
    assert (cash.type, cash.amount, cash.available, cash.tendered) == ('cash-out', 60, 60, 60)
    assert (cash.signed_amount, cash.signed_available) == (-60, -60)
    assert _save(amount='25.00').type == 'cash-in'


@pytest.mark.parametrize('data, code', [({'amount': '-60.00'}, 'cash_amount_positive'),
                                        ({'amount': '60.00', 'type': 'disbursed'}, 'cash_type')])
def test_a_negative_amount_or_an_unknown_direction_is_refused(data, code):
    with pytest.raises(Refused) as refused:
        Cash(**data).save()
    assert refused.value.code == code
    with pytest.raises(IntegrityError), transaction.atomic():
        Cash.objects.bulk_create([Cash(amount=Decimal('-1'))])


def test_an_applied_cash_keeps_its_direction():
    customer = Customer.objects.create(company='Ann')
    invoice = Invoice.objects.create(customer_id=customer.pk, status='released')
    InvoiceLine.objects.create(invoice=invoice, item={'description': 'Work'}, quantity={'active': 1}, price={'unit': 60})
    run_command(Actor.system(), 'add_cash', 'invoice', invoice.pk, {'amount': 60, 'method': 'check'})
    cash = Cash.objects.get(invoice_id=invoice.pk)
    with pytest.raises(Refused) as refused:
        save_record(Actor.system(), {'model_name': 'cash', 'id': cash.pk, 'type': 'cash-out'})
    assert refused.value.code == 'cash_settled'


def test_a_bill_is_paid_and_a_credit_memo_refunded_by_positive_cash(chart_of_accounts):
    vendor, customer = Vendor.objects.create(company='Mill'), Customer.objects.create(company='Ann')
    receipt = Receipt.objects.create(vendor_id=vendor.pk, terms='N30')
    ReceiptLine.objects.create(receipt=receipt, item={'description': 'Freight'}, quantity={'active': 1}, cost={'unit': 100})
    memo = Invoice.objects.create(customer_id=customer.pk, status='released')
    InvoiceLine.objects.create(invoice=memo, item={'description': 'Back'}, quantity={'active': -1}, price={'unit': 50})
    run_command(Actor.system(), 'add_cash', 'receipt', receipt.pk, {'amount': 40, 'method': 'check'})
    run_command(Actor.system(), 'add_cash', 'invoice', memo.pk, {'amount': -20, 'method': 'check'})
    paid, refund = Cash.objects.get(receipt_id=receipt.pk), Cash.objects.get(invoice_id=memo.pk)
    assert [(c.type, c.amount, c.available) for c in (paid, refund)] == [('cash-out', 40, 0), ('cash-out', 20, 0)]
    receipt.refresh_from_db(), memo.refresh_from_db()
    assert (receipt.totals['balance'], memo.totals['balance']) == (60, -30)
    assert check_cash_available() == []
    assert journalize_cash(paid.pk)['created'] == 2
    assert sorted((r.debit or 0, r.credit or 0) for r in GlJournal.objects.filter(source_model='cash', source_id=paid.pk)) == [
        (0, 40), (40, 0)]


def test_the_migration_turns_the_stored_payments_out_once():
    turn = importlib.import_module('apps.transactions.migrations.0085_a_cash_amount_is_positive')
    customer = Customer.objects.create(company='Ann')
    out = Cash.objects.create(customer_id=customer.pk, type='cash-out', amount=Decimal('30'), status='complete')
    came = Cash.objects.create(customer_id=customer.pk, amount=Decimal('10'), status='complete')
    row = Ledger.objects.get(model_name='cash', parent_id=out.pk)
    with connection.cursor() as cursor:
        cursor.execute('SET CONSTRAINTS ALL IMMEDIATE')
        cursor.execute('ALTER TABLE transactions_cash DROP CONSTRAINT cash_amount_is_positive')
    Cash.objects.filter(pk=out.pk).update(amount=-30, available=-20, type='cash-in')
    Cash.objects.filter(pk=came.pk).update(type='cash-out')
    assert not turn.converted(connection, 'transactions_cash')
    held = {c.pk: Cash.objects.get(pk=c.pk).version for c in (out, came)}
    assert turn.turn_amounts(Cash) == (1, 1)
    out.refresh_from_db(), came.refresh_from_db()
    assert {c.pk: c.version - 1 for c in (out, came)} == held       # a form opened before is refused
    assert (out.type, out.amount, out.available, out.metadata['amount_was']) == ('cash-out', 30, 20, '-30.00')
    assert (came.type, came.amount) == ('cash-in', 10)
    assert turn.turn_amounts(Cash) == (0, 0)
    out.save()
    again = Ledger.objects.get(model_name='cash', parent_id=out.pk)
    assert again.value_original == row.value_original == 30


def test_the_migration_corrects_the_type_lists_and_the_dashboard_card():
    turn = importlib.import_module('apps.transactions.migrations.0085_a_cash_amount_is_positive')
    old = [{'label': 'Received (AR)', 'value': 'received'}, {'label': 'Disbursed (AP)', 'value': 'disbursed'}]
    model = Setting.objects.filter(purpose='wc:model', parent_model='cash').first() or Setting(
        purpose='wc:model', parent_model='cash')
    model.config = {**(model.config or {}), 'selectlists': {'type': [*old, {'label': 'Cash In', 'value': 'cash-in'}]}}
    new = turn.setting_config('wc:model', 'cash', {**model.config, 'behaviors': {'type': {'options': old}}})
    assert [o['value'] for o in new['selectlists']['type']] == ['cash-in', 'cash-out']
    assert [o['value'] for o in new['behaviors']['type']['options']] == ['cash-in', 'cash-out']
    card = {'cards': {'cash': {'metrics': [{'label': 'Disbursed', 'filters': {'amount__lt': 0}}]}}}
    assert turn.setting_config('wc:dd_card', '', card)['cards']['cash']['metrics'][0]['filters'] == {'type': 'cash-out'}
