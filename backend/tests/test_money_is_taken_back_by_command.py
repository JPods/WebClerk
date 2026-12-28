"""Unapply and a credit transfer are the invoice's commands (a bill's too, for unapply), beside apply_balance and
add_cash: no _manage action does the same (L2b-006), and each names the person (L2b-008)."""
import pytest

from apps.accounts.models import Term
from apps.core.models.pending import Pending
from apps.core.services.door import Actor, Refused
from apps.core.services.verbs import run_command
from apps.orgs.models import Customer, Vendor
from apps.transactions.models import Cash, Invoice, InvoiceLine, Receipt, ReceiptLine
from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice
from apps.transactions.services.cash.cash_pending_receipt import apply_cash_to_receipt
from tests.command_roles import login, shipped_access  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def books(shipped_access):  # noqa: F811
    Term.objects.get_or_create(ida='N30', defaults={'name': 'N30', 'is_active': True})
    return Actor(user=login('accounting')[0])


@pytest.fixture
def buyer(books):
    return Customer.objects.create(security_level=1, company='Ann')


def _invoice(buyer, total):
    invoice = Invoice.objects.create(security_level=1, customer_id=buyer.pk, terms='N30', status='released', finance={'sales_tax_rate': 0})
    InvoiceLine.objects.create(invoice=invoice, item={'description': 'Work'}, quantity={'active': 1 if total > 0 else -1},
                               price={'unit': abs(total)})
    invoice.refresh_from_db()
    return invoice


def _code(actor, *command):
    with pytest.raises(Refused) as refused:
        run_command(actor, *command)
    return refused.value.status, refused.value.code


def test_unapply_names_the_person_and_only_undoes_this_documents_own(books, buyer):
    invoice, other = _invoice(buyer, 100.0), _invoice(buyer, 100.0)
    cash = Cash.objects.create(security_level=1, amount='60', method='check', status='complete', customer_id=buyer.pk)
    pending = apply_cash_to_invoice(cash.pk, invoice.pk, 60)['pending_id']

    why = {'application': pending, 'reason': 'wrong invoice'}
    assert _code(books, 'unapply', 'invoice', other.pk, why) == (404, 'application_not_here')
    sales = Actor(user=login('sales')[0])
    assert _code(sales, 'unapply', 'invoice', invoice.pk, why)[0] == 403

    out = run_command(books, 'unapply', 'invoice', invoice.pk, why)
    invoice.refresh_from_db(), cash.refresh_from_db()
    assert (invoice.totals['received'], invoice.totals['balance'], cash.available) == (0, 100.0, 60)
    reversal = Pending.objects.get(changes__reverses=pending)
    assert reversal.changes['acted_by'] == books.user_id and out['unapplied'] == 60
    assert _code(books, 'unapply', 'invoice', invoice.pk, why) == (404, 'application_not_here')


def test_a_bills_payment_is_unapplied_on_the_bill(books):
    mill = Vendor.objects.create(security_level=1, company='Mill')
    bill = Receipt.objects.create(security_level=1, vendor_id=mill.pk, terms='N30')
    ReceiptLine.objects.create(receipt=bill, item={'description': 'Freight'}, quantity={'active': 1}, cost={'unit': 25})
    cash = Cash.objects.create(security_level=1, type='cash-out', amount='25', method='check', status='complete', vendor_id=mill.pk)
    pending = apply_cash_to_receipt(cash.pk, bill.pk, 25)['pending_id']
    listed, = run_command(books, 'applied', 'receipt', bill.pk, {})['applications']
    assert (listed['application'], listed['cash_id'], listed['amount']) == (pending, cash.pk, 25)
    assert _code(books, 'unapply', 'receipt', bill.pk, {'application': pending}) == (400, 'reason_required')
    run_command(books, 'unapply', 'receipt', bill.pk, {'application': pending, 'reason': 'wrong bill'})
    bill.refresh_from_db()
    assert (bill.totals['paid'], bill.totals['balance']) == (0, 25.0)


def test_a_bill_locked_by_hand_refuses_it_from_the_bill_and_from_the_cash_alike(books):
    """Q820 (Bill, 2026-12-28): an admin unlocks it first."""
    mill = Vendor.objects.create(security_level=1, company='Mill')
    bill = Receipt.objects.create(security_level=1, vendor_id=mill.pk, terms='N30')
    ReceiptLine.objects.create(receipt=bill, item={'description': 'Freight'}, quantity={'active': 1}, cost={'unit': 25})
    cash = Cash.objects.create(security_level=1, type='cash-out', amount='25', method='check', status='complete', vendor_id=mill.pk)
    pending = apply_cash_to_receipt(cash.pk, bill.pk, 25)['pending_id']
    lock = {'dt': 1, 'by': {'name': 'Ann'}, 'reason': 'zz', 'status_before': bill.status}
    Receipt.objects.filter(pk=bill.pk).update(metadata={'health': {'lock': lock}}, status='locked')
    said = set()
    for command, model, pk in (('unapply', 'receipt', bill.pk), ('unapply', 'cash', cash.pk)):
        with pytest.raises(Refused) as refused:
            run_command(books, command, model, pk, {'application': pending, 'reason': 'wrong bill'})
        assert refused.value.code == 'document_locked', (command, model)
        said.add(refused.value.message)
    assert len(said) == 1
    Receipt.objects.filter(pk=bill.pk).update(metadata={}, status=bill.status)
    run_command(books, 'unapply', 'cash', cash.pk, {'application': pending, 'reason': 'wrong bill'})
    bill.refresh_from_db()
    assert bill.totals['balance'] == 25.0


def test_a_credit_moves_as_the_person_and_only_where_it_may(books, buyer):
    memo, invoice = _invoice(buyer, -50.0), _invoice(buyer, 100.0)
    stranger = _invoice(Customer.objects.create(security_level=1, company='Bob'), 100.0)
    ask = {'invoice_id': invoice.pk, 'amount': 40, 'reason': 'return credit'}
    assert _code(books, 'transfer_credit', 'invoice', memo.pk, {**ask, 'invoice_id': stranger.pk}) == (409, 'transfer_refused')
    assert _code(books, 'transfer_credit', 'invoice', memo.pk, {**ask, 'amount': 0}) == (400, 'amount_required')

    out = run_command(books, 'transfer_credit', 'invoice', memo.pk, ask)
    invoice.refresh_from_db(), memo.refresh_from_db()
    assert (invoice.totals['balance'], memo.totals['balance']) == (60.0, -10.0)
    cash = Cash.objects.get(pk=out['cash_id'])
    assert (cash.method, cash.amount, cash.customer_id) == ('credit-transfer', 0, buyer.pk)
    assert {p.changes['acted_by'] for p in Pending.objects.filter(changes__cash_id=cash.pk)} == {books.user_id}


def test_no_manage_action_moves_cash():
    from apps.core.views import manage_view
    gone = {'apply_cash_to_invoice', 'apply_pending_cash_entries', 'apply_cash_to_receipt', 'unapply_cash_application',
            'transfer_credit'}
    source = open(manage_view.__file__).read()
    assert not {name for name in gone if f'"{name}"' in source}
