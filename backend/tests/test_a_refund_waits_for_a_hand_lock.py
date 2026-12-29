"""A refund opens the invoice it takes money off, so an invoice locked by hand is unlocked first (Bill, 2026-12-28,
Q829), and the refusal comes before the card processor is asked: no money moves on a refused refund."""
from decimal import Decimal

import pytest

from apps.core.services import verbs
from apps.core.services.door import Refused
from apps.core.services.verbs import run_command
from apps.transactions.models import Invoice
from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice
from tests.test_a_card_payment_goes_through_the_door import dual_pricing  # noqa: F401
from tests.test_a_hand_lock_holds_a_receipt import boss  # noqa: F401
from tests.test_a_refund_is_recorded_and_posted_or_neither import paid  # noqa: F401
from tests.test_a_refund_posts_with_the_refund import _agrees, _entries
from tests.test_cash_commands import _balance, _spreedly, gateway, invoice  # noqa: F401
from tests.test_the_person_splits_a_refund import _split

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]
YES = (200, {'transaction': {'succeeded': True, 'state': 'succeeded', 'token': 'zz-refund'}})


def _refund(actor, cash, capture, **data):
    with capture(execute=True):
        return verbs.run(actor, 'refund', 'cash', {'id': cash.pk, **data})


def _locked_out(act):
    with pytest.raises(Refused) as refused:
        act()
    assert (refused.value.status, refused.value.code) == (409, 'document_locked'), refused.value.message
    assert 'unlock it first' in refused.value.message


def _stored(model, pk):
    return model.objects.filter(pk=pk).values().get()


@pytest.mark.parametrize('body', [{}, _split(5000, 150)])
def test_nothing_is_sent_and_nothing_changes_until_it_is_unlocked(
        paid, invoice, boss, monkeypatch, django_capture_on_commit_callbacks, body):  # noqa: F811
    calls = _spreedly(monkeypatch, {'void': YES, 'credit': YES})
    run_command(boss, 'lock', 'invoice', invoice.pk, {'reason': 'x'})
    before = _stored(type(paid), paid.pk), _stored(Invoice, invoice.pk), _entries(paid)
    _locked_out(lambda: _refund(boss, paid, django_capture_on_commit_callbacks, **body))
    assert calls == [], 'the card processor was asked'
    assert (_stored(type(paid), paid.pk), _stored(Invoice, invoice.pk), _entries(paid)) == before

    run_command(boss, 'unlock', 'invoice', invoice.pk, {'reason': 'x'})
    _refund(boss, paid, django_capture_on_commit_callbacks, **body)
    assert calls and _balance(invoice) == (Decimal('48.5') if body else Decimal('100'))
    _agrees(paid)


def test_a_refund_of_money_on_no_locked_invoice_goes_through(
        paid, invoice, boss, monkeypatch, django_capture_on_commit_callbacks):  # noqa: F811
    """It touches only what its money is on: 60.00 taken back off the invoice first is refunded from the Cash."""
    [row] = run_command(boss, 'applied', 'cash', paid.pk, {})['applications']
    run_command(boss, 'unapply', 'cash', paid.pk, {'application': row['application'], 'reason': 'x'})
    apply_cash_to_invoice(paid.pk, invoice.pk, Decimal('40.00'))
    run_command(boss, 'lock', 'invoice', invoice.pk, {'reason': 'x'})
    calls = _spreedly(monkeypatch, {'void': YES, 'credit': YES})
    _refund(boss, paid, django_capture_on_commit_callbacks, **_split(6000, 0))
    assert calls and _balance(invoice) == Decimal('60')
    _locked_out(lambda: _refund(boss, paid, django_capture_on_commit_callbacks, **_split(1, 0)))


def test_a_refund_of_unknown_outcome_is_settled_as_refunded_after_the_unlock(
        paid, invoice, boss, monkeypatch, django_capture_on_commit_callbacks):  # noqa: F811
    import requests
    _spreedly(monkeypatch, {'credit': requests.Timeout('none')})
    _refund(boss, paid, django_capture_on_commit_callbacks, **_split(5000, 150))
    run_command(boss, 'lock', 'invoice', invoice.pk, {'reason': 'x'})
    _locked_out(lambda: run_command(boss, 'settle_refund', 'cash', paid.pk, {'outcome': 'refunded'}))
    paid.refresh_from_db()
    assert paid.status == 'refund-unknown' and _balance(invoice) == 0
    run_command(boss, 'unlock', 'invoice', invoice.pk, {'reason': 'x'})
    run_command(boss, 'settle_refund', 'cash', paid.pk, {'outcome': 'refunded'})
    assert _balance(invoice) == Decimal('48.5')
    _agrees(paid)
