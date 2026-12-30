"""A payment event records the outcome of a card charge that is still waiting for it, and of nothing else (scrub of the gateway,
2026-12-29, G1 and G2; S3 for the log). G1: "a replayed or late succeeded event turns a refunded card Cash back into a full,
unapplied payment". G2: "an event that names a Cash by order reference can settle, or fail, a Cash that is not a card charge"."""
import logging
from decimal import Decimal

import pytest

from apps.transactions.models import Cash
from apps.transactions.services.cash import cash_commands
from apps.core.services import verbs
from apps.core.services.door import Actor
from tests.test_cash_commands import _late, gateway, invoice, signed  # noqa: F401

pytestmark = pytest.mark.django_db


def _event(**says):
    """The event as the public door hands it to cash~receive (not by HTTP: that door counts requests per minute)."""
    return verbs.run_command(Actor.anonymous(), 'receive', 'cash', None, {'_provider': 'spreedly', '_read_event': lambda: signed(**says)})


def _held(cash):
    cash.refresh_from_db()
    return cash.purpose, cash.status, Decimal(cash.available or 0), cash.gateway_transaction_id


@pytest.mark.parametrize('status', ['refunded', 'partially-refunded'])
def test_a_replayed_succeeded_event_leaves_a_refunded_card_cash_refunded(
        invoice, gateway, django_capture_on_commit_callbacks, caplog, status):  # noqa: F811
    """A card charge of 100; the invoice was paid another way before the answer landed, so the charge completed unapplied and no
    Pending carries its event. The 100 was refunded. The event arrives again: the cash is still refunded, with nothing available."""
    cash = _late(invoice, gateway, django_capture_on_commit_callbacks)
    # As the charge's answer and then Refund left it: a payment of 100, refunded, its token stamped, nothing applied by the charge.
    Cash.objects.filter(pk=cash.pk).update(purpose='payment', status=status, amount=Decimal('100.00'), available=0,
                                           gateway_transaction_id='txn-1')
    with caplog.at_level(logging.WARNING, logger=cash_commands.logger.name):
        assert _event() == {'status': 'ok'}
    assert _held(cash)[1:3] == (status, Decimal('0'))
    assert any(f'cash {cash.pk}' in r.getMessage() and 'Nothing was changed' in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize('state', ['succeeded', 'failed'])
@pytest.mark.parametrize('what', ['a check', 'a journalized check', 'a failed card charge'])
def test_an_event_that_names_a_cash_by_order_reference_touches_only_a_charge_still_out(
        invoice, gateway, what, state):  # noqa: F811
    """The processor holds a charge wc3-<n> this database does not know as cash n (a restored backup). Cash n here is something else."""
    cash = Cash.objects.create(type='cash-in', amount=Decimal('40.00'), method='check', status='released', purpose='payment',
                               invoice_id=invoice.pk, customer_id=invoice.customer_id)
    if what == 'a journalized check':
        Cash.objects.filter(pk=cash.pk).update(dt_journaled=1, reconciled=True)
    if what == 'a failed card charge':
        Cash.objects.filter(pk=cash.pk).update(purpose=cash_commands.PAYSERVICE, method='card', status='failed', amount=0, available=0)
    before = _held(cash)
    gateway.states['txn-9'], gateway.orders['txn-9'] = state, f'wc3-{cash.pk}'
    assert _event(token='txn-9') == {'status': 'ok'}
    assert _held(cash) == before


def test_a_charge_still_out_is_found_by_its_order_reference_as_before(
        invoice, gateway, django_capture_on_commit_callbacks):  # noqa: F811
    cash = _late(invoice, gateway, django_capture_on_commit_callbacks)
    assert cash.gateway_transaction_id == '' and _event() == {'status': 'ok'}
    assert _held(cash)[:2] == ('payment', 'complete')


def test_an_outcome_is_not_recorded_on_a_cash_that_is_no_charge_waiting(invoice):  # noqa: F811
    check = Cash.objects.create(type='cash-in', amount=Decimal('40.00'), method='check', status='released', purpose='payment')
    before = _held(check)
    assert cash_commands.record_outcome(check.pk, state='succeeded', txn={'token': 'txn-x'}) is None
    assert cash_commands.record_outcome(check.pk, state='failed', txn={'token': 'txn-x'}) is None
    assert _held(check) == before


def test_a_confirmed_charge_with_no_cash_here_is_logged_as_a_fault_and_answered_ok(db, gateway, caplog):  # noqa: F811
    gateway.states['txn-7'], gateway.orders['txn-7'] = 'succeeded', 'wc3-99999999'
    with caplog.at_level(logging.ERROR, logger=cash_commands.logger.name):
        assert _event(token='txn-7') == {'status': 'ok'}
    assert [r.levelname for r in caplog.records if 'txn-7' in r.getMessage() and 'wc3-99999999' in r.getMessage()] == ['ERROR']
