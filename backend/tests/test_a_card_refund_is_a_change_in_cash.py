"""A refund of a card payment is a change in cash, and every change in cash is a Pending (Bill, Q557). One finished cash-change
Pending per refund, whether the money was on a document or not (Bill, Q865: yes). Gateway scrub, owner question 2: a refund of card
money that was applied to nothing wrote no Pending at all, only the entry on the Cash and its GL entry."""
from decimal import Decimal

import pytest

from apps.core.models.pending import CASH_CHANGE_PURPOSE, Pending
from apps.core.services import verbs
from apps.core.services.door import Actor
from apps.transactions.services.cash import cash_commands
from apps.transactions.services.cash.cash_pending import unapply_cash_application
from tests.test_cash_commands import _applications, _pay, _payservice_cash, gateway, invoice  # noqa: F401

pytestmark = pytest.mark.django_db


def _refunded(cash):
    return list(Pending.objects.filter(purpose=CASH_CHANGE_PURPOSE, model_name='cash', record_id=str(cash.pk),
                                       changes__event='refunded').order_by('pk'))


def _refund(cash, capture, **data):
    with capture(execute=True):
        verbs.run(Actor.system(), 'refund', 'cash', {'id': cash.pk, **data})


def test_a_refund_of_money_applied_to_nothing_writes_one_pending_per_refund(invoice, gateway,  # noqa: F811
                                                                            django_capture_on_commit_callbacks):
    cash = _payservice_cash(invoice)
    _pay(cash, django_capture_on_commit_callbacks)
    unapply_cash_application(_applications(cash).get().pk, reason='moved elsewhere')
    assert _refunded(cash) == []
    _refund(cash, django_capture_on_commit_callbacks, amount_cents=3000)
    [first] = _refunded(cash)
    assert first.dt_processed and first.changes['refund'] == 30.0 and first.changes['amount'] == 100.0
    assert first.changes['gateway_event_id'] and 'cash_id' not in first.changes        # it is no application
    assert not Pending.objects.filter(changes__reverses__isnull=False, changes__cash_id=cash.pk,
                                      changes__gateway_event_id__startswith=first.changes['gateway_event_id']).exists()
    _refund(cash, django_capture_on_commit_callbacks, amount_cents=2000)
    assert [p.changes['refund'] for p in _refunded(cash)] == [30.0, 20.0]
    cash.refresh_from_db()
    assert cash.available == Decimal('50.00')


def test_a_refund_of_money_on_an_invoice_writes_one_too_beside_the_reversal(invoice, gateway,  # noqa: F811
                                                                            django_capture_on_commit_callbacks):
    cash = _payservice_cash(invoice)
    _pay(cash, django_capture_on_commit_callbacks)
    _refund(cash, django_capture_on_commit_callbacks)
    [only] = _refunded(cash)
    assert only.changes['refund'] == 100.0
    assert Pending.objects.filter(changes__reverses__isnull=False, changes__cash_id=cash.pk).count() == 1


def test_the_same_refund_recorded_again_writes_no_second_pending(invoice, gateway,  # noqa: F811
                                                                 django_capture_on_commit_callbacks):
    cash = _payservice_cash(invoice)
    _pay(cash, django_capture_on_commit_callbacks)
    _refund(cash, django_capture_on_commit_callbacks)
    [only] = _refunded(cash)
    assert cash_commands.record_refund(cash.pk, 10000, event_id=only.changes['gateway_event_id']) is None
    assert len(_refunded(cash)) == 1
