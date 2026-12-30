"""A refund of a card payment is a change in cash, and every change in cash is a Pending (Bill, Q557). Each refunded dollar is in
exactly one Pending (Bill, Q865, as the lead read it 2026-12-29): what came off a document is in that application's reversal, and
what was on no document, which had no Pending at all (gateway scrub, owner question 2), is in one finished cash-change Pending.
Neither Pending is summed into a balance twice: what a cash has left is its amount less its applications less its refunds."""
from decimal import Decimal

import pytest

from apps.core.models.pending import CASH_CHANGE_PURPOSE, Pending
from apps.core.services import verbs
from apps.core.services.balance_checker import check_balances, check_cash_available
from apps.core.services.door import Actor
from apps.transactions.services.cash import cash_commands
from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice, unapply_cash_application
from tests.test_cash_commands import _applications, _balance, _pay, _payservice_cash, gateway, invoice  # noqa: F401

pytestmark = pytest.mark.django_db


def _on_none(cash):
    """What the cash-change Pendings say was refunded off no document."""
    return [Decimal(str(p.changes['refund'])) for p in Pending.objects.filter(
        purpose=CASH_CHANGE_PURPOSE, model_name='cash', record_id=str(cash.pk), changes__event='refunded').order_by('pk')]


def _off_documents(cash):
    """What the reversals written by a refund say came off a document."""
    return [-Decimal(str(p.changes['amount'])) for p in Pending.objects.filter(
        changes__reverses__isnull=False, changes__cash_id=cash.pk, changes__gateway_event_id__isnull=False).order_by('pk')]


def _refund(cash, capture, **data):
    with capture(execute=True):
        verbs.run(Actor.system(), 'refund', 'cash', {'id': cash.pk, **data})
    cash.refresh_from_db()


def _findings(cash):
    """What the balance check finds in cash, Pendings, the ledger and the GL."""
    assert not check_cash_available(cash_id=cash.pk)
    return sorted((f['check'], f['model'], f['record_id']) for f in check_balances(scope=('cash', 'pending', 'gl'))['findings'])


def _charged(invoice, capture):
    """A card payment of 100.00 on an invoice of 100.00 whose ledger rows exist (the fixture's invoice is made without them)."""
    from apps.accounts.services import ledger_balance
    ledger_balance.on_invoice_save(invoice, replace_ledgers=True)
    cash = _payservice_cash(invoice)
    _pay(cash, capture)
    return cash


@pytest.mark.parametrize('applied, refund, off_documents, on_none, available, owed', [
    (100, 100, [100], [], 0, 100),          # all of it was on the invoice: the reversal says it, and nothing says it twice
    (0, 30, [], [30], 70, 100),             # none of it was: one cash-change Pending, which nothing said before
    (60, 70, [30], [40], 0, 70),            # 40 the cash still held, then 30 off the invoice: one Pending each
])
def test_each_refunded_dollar_is_in_exactly_one_pending(invoice, gateway, django_capture_on_commit_callbacks,  # noqa: F811
                                                        applied, refund, off_documents, on_none, available, owed):
    cash = _charged(invoice, django_capture_on_commit_callbacks)
    if applied != 100:
        unapply_cash_application(_applications(cash).get().pk, reason='moved elsewhere')
        if applied:
            assert apply_cash_to_invoice(cash.pk, invoice.pk, Decimal(applied))['applied']
    assert _findings(cash) == []
    _refund(cash, django_capture_on_commit_callbacks, amount_cents=refund * 100)
    assert (_off_documents(cash), _on_none(cash)) == (off_documents, on_none)
    assert sum(_off_documents(cash)) + sum(_on_none(cash)) == refund          # every dollar once, none twice
    assert cash.available == Decimal(available) and _balance(invoice) == Decimal(owed)
    assert _findings(cash) == [], 'the refund put cash, a Pending, the ledger or the GL out of balance'


def test_two_refunds_of_unapplied_money_write_one_each_and_a_replay_writes_none(invoice, gateway,  # noqa: F811
                                                                              django_capture_on_commit_callbacks):
    cash = _charged(invoice, django_capture_on_commit_callbacks)
    unapply_cash_application(_applications(cash).get().pk, reason='moved elsewhere')
    _refund(cash, django_capture_on_commit_callbacks, amount_cents=3000)
    _refund(cash, django_capture_on_commit_callbacks, amount_cents=2000)
    assert _on_none(cash) == [30, 20] and _off_documents(cash) == [] and cash.available == Decimal('50.00')
    first = Pending.objects.filter(purpose=CASH_CHANGE_PURPOSE, record_id=str(cash.pk), changes__event='refunded').first()
    assert first.dt_processed and 'cash_id' not in first.changes                # finished, and no application
    event = first.changes['gateway_event_id']
    assert cash_commands.record_refund(cash.pk, 3000, event_id=event) is None
    assert cash_commands.reverse_refund(cash.pk, event) == Decimal('0')
    assert _on_none(cash) == [30, 20] and _findings(cash) == []
