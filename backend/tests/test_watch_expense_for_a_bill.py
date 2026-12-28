"""Alice asks whether a payment posted as an expense was for a bill that is still open (Bill, 2026-12-20,
Q420: "users may pay a vendor by their checkbook, load the expense records, then create a purchase
document"). She asks; she changes nothing."""
from decimal import Decimal

import pytest

from apps.accounts.models import GlJournal, Ledger
from apps.accounts.services.journalize import journalize_cash
from apps.ai_assistant.models.alice import AliceObservation
from apps.ai_assistant.services.watch_accounting import check_expense_for_a_bill, run_accounting_watchdog
from apps.orgs.models import Customer, Vendor
from apps.transactions.models import Cash, Purchase, PurchaseLine, Receipt, ReceiptLine
from apps.transactions.services.cash.cash_pending_receipt import apply_cash_to_receipt
from tests.helpers.cash import flow

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]


@pytest.fixture
def vendor():
    return Vendor.objects.create(company='Checkbook Vendor')


def _expense(vendor, amount='-100.00', post=True, **fields):
    cash = Cash.objects.create(vendor_id=vendor and vendor.pk, **flow(amount), method='check',
                               status='complete', **fields)
    if post:
        assert journalize_cash(cash.pk)['created'] == 2
    return cash


def _purchase(vendor, total=100.0):
    purchase = Purchase.objects.create(vendor_id=vendor.pk, terms='N30', status='released')
    PurchaseLine.objects.create(purchase=purchase, item={'description': 'Parts'}, quantity={'active': 1},
                                cost={'unit': total})
    purchase.refresh_from_db()
    assert purchase.totals['total'] == total
    return purchase


def _receipt(vendor, total=100.0, **fields):
    receipt = Receipt.objects.create(vendor_id=vendor.pk, terms='N30', **fields)
    ReceiptLine.objects.create(receipt=receipt, item={'description': 'Parts'}, quantity={'active': 1},
                               cost={'unit': total})
    receipt.refresh_from_db()
    return receipt


def _asked():
    return list(AliceObservation.objects.filter(dedup_key__startswith='expense_for_bill_').order_by('pk'))


@pytest.mark.parametrize('paid_first', [True, False])
@pytest.mark.parametrize('bill', [_purchase, _receipt])
def test_paid_by_checkbook_and_bought_is_asked_once_about_both_records(vendor, paid_first, bill):
    if paid_first:
        cash, doc = _expense(vendor), bill(vendor)
    else:
        doc, cash = bill(vendor), _expense(vendor)
    before = (GlJournal.objects.count(), Ledger.objects.count(), Cash.objects.get(pk=cash.pk).version)
    first, again = check_expense_for_a_bill(), check_expense_for_a_bill()
    question, = _asked()
    assert (first['observations'], again['observations'], again['possible_bills']) == (1, 0, 1)
    assert question.message.startswith('Is this payment for this bill?')
    assert (question.target_model, question.record_id, question.priority) == ('cash', cash.pk, 1)
    assert f'Cash #{cash.pk}' in question.message and f'{doc._meta.model_name} #{doc.pk}' in question.message
    assert before == (GlJournal.objects.count(), Ledger.objects.count(), Cash.objects.get(pk=cash.pk).version)


def test_a_different_amount_is_asked_below_an_equal_one(vendor):
    other = Vendor.objects.create(company='Other Vendor')
    _expense(vendor, '-75.00')
    _receipt(vendor)
    _expense(other)
    _receipt(other)
    check_expense_for_a_bill()
    equal, differs = _asked()
    assert ('Other Vendor' in equal.message, equal.priority) == (True, 1)
    assert differs.priority == 0 and 'The amounts differ' in differs.detail


def test_the_bill_the_payment_names_is_the_one_asked_about(vendor):
    named = _receipt(vendor, 60.0)
    _receipt(vendor, 100.0)
    _expense(vendor, reference_number=f'chk 88 {named.ida}')
    check_expense_for_a_bill()
    question, = _asked()
    assert f'receipt #{named.pk}' in question.message and 'reference number matches' in question.detail


def test_a_purchase_received_later_is_the_same_question(vendor):
    purchase = _purchase(vendor)
    _expense(vendor)
    check_expense_for_a_bill()
    _receipt(vendor, source_type='purchase-receipt', parent_model='purchase', parent_id=purchase.pk)
    assert check_expense_for_a_bill()['possible_bills'] == 1
    assert len(_asked()) == 1


def test_a_prepayment_or_one_not_posted_is_not_asked_about(vendor):
    _receipt(vendor)
    _expense(vendor, category='prepayment')
    _expense(vendor, post=False)
    assert check_expense_for_a_bill()['possible_bills'] == 0 and not _asked()


def test_a_vendor_with_nothing_open_is_not_asked_about(vendor):
    """Fuel: paid by expense only. And a vendor whose bill another payment settled."""
    _expense(Vendor.objects.create(company='Fuel Stop'))
    receipt = _receipt(vendor)
    paid = _expense(vendor, category='prepayment')
    assert apply_cash_to_receipt(paid.pk, receipt.pk, 100)['applied']
    _expense(vendor)
    out = check_expense_for_a_bill()
    assert (out['expenses_checked'], out['possible_bills'], out['observations']) == (2, 0, 0)


def test_an_expense_that_names_no_vendor_is_counted_and_said(vendor):
    _expense(None)
    _expense(None, '-20.00')
    _expense(None, '-5.00', customer_id=Customer.objects.create(company='Refunded').pk)     # a refund
    assert check_expense_for_a_bill()['no_vendor'] == 2 and check_expense_for_a_bill()['observations'] == 0
    said, = AliceObservation.objects.filter(dedup_key__startswith='expense_no_vendor_')
    assert said.message == '2 payments posted as an expense name no vendor'


def test_it_runs_with_the_nightly_watch(vendor):
    _expense(vendor)
    _receipt(vendor)
    assert run_accounting_watchdog()['expense_for_a_bill']['possible_bills'] == 1


def test_an_expense_already_applied_to_a_bill_is_said_outright(vendor):
    """Possible before the refusal: posted as an expense, then applied."""
    receipt, cash = _receipt(vendor), _expense(vendor, post=False)
    assert apply_cash_to_receipt(cash.pk, receipt.pk, 100)['applied']
    GlJournal.objects.create(account='6950-general_admin', debit=100.0, source_model='cash', source_id=cash.pk)
    assert check_expense_for_a_bill()['counted_twice'] == 1
    said = AliceObservation.objects.get(dedup_key=f'expense_and_bill_{cash.pk}')
    assert 'the cost is counted twice' in said.message and said.priority == 2
