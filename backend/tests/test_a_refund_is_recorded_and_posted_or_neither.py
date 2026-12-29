"""A refund and its journal entry are kept in one transaction (review of release/next-20261228, S1): recorded apart, a
process that stopped between them left the journal short for good, and neither check_balances nor a later refund said so.
The figures are the review's: 103.00 with 3.00 of surcharge on an invoice of 100.00."""
from decimal import Decimal

import pytest

from apps.accounts.models import GlJournal
from apps.accounts.services import refund_entry
from apps.core.services import verbs
from apps.core.services.balance_checker import check_balances
from apps.core.services.door import Refused
from apps.core.services.verbs import run_command
from apps.transactions.services.cash import cash_commands
from tests.test_a_card_payment_goes_through_the_door import dual_pricing  # noqa: F401
from tests.test_a_refund_posts_with_the_refund import AR, BANK, INCOME, SYS, _agrees, _cannot, _entries, _journalize
from tests.test_cash_commands import _balance, _payservice_cash, _refund_answer, gateway, invoice  # noqa: F401
from tests.test_the_person_splits_a_refund import _split

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]
OWN = {BANK: 103.0, AR: -100.0, INCOME: -3.0}


class Died(BaseException):
    """The process stops: no ``except Exception`` answers it."""


def _die(*args, **kwargs):
    raise Died()


@pytest.fixture
def paid(invoice, gateway, dual_pricing, django_capture_on_commit_callbacks):  # noqa: F811
    from apps.core.models import Setting
    Setting.objects.filter(purpose='wc:dual_pricing').update(
        config={'enabled': True, 'card_rate': 3.0, 'apply_before_tax': False})
    cash = _payservice_cash(invoice)
    with django_capture_on_commit_callbacks(execute=True):
        verbs.run(SYS, 'pay', 'cash', {'id': cash.pk, 'payment_method_token': 'pm-1', 'amount': '100.00', 'charged': 103})
    cash.refresh_from_db()
    assert (cash.amount, cash.fee_amount) == (Decimal('103.00'), Decimal('3.00'))
    _journalize(cash)
    return cash


@pytest.mark.parametrize('step', ['reverse_refund', '_post_refund'])
def test_a_stop_part_way_leaves_none_of_it_and_the_cash_says_a_refund_is_out(
        paid, invoice, monkeypatch, django_capture_on_commit_callbacks, step):  # noqa: F811
    with monkeypatch.context() as stopped:
        stopped.setattr(cash_commands, step, _die)
        with pytest.raises(Died):
            _refund_answer(paid, django_capture_on_commit_callbacks, **_split(5000, 150))
    paid.refresh_from_db()
    assert paid.status == 'refund-unknown' and not paid.metadata.get('refunds')
    assert _entries(paid) == {'': OWN} and _balance(invoice) == 0
    _agrees(paid)
    with pytest.raises(Refused) as refused:                                # it is not passed over by the next refund
        _refund_answer(paid, django_capture_on_commit_callbacks, **_split(1000, 0))
    assert refused.value.code == 'refund_unsettled'

    # Settled by a person, the refund, its reversal and its entry are all there; and the next refund goes on from it.
    paid.metadata['refund_asked']['answered'] = True                       # past the minutes it may still be answering
    paid.save(update_fields=['metadata'])
    run_command(SYS, 'settle_refund', 'cash', paid.pk, {'outcome': 'refunded'})
    assert [e for name, e in _entries(paid).items() if name] == [{AR: 48.5, INCOME: 1.5, BANK: -50.0}]
    assert _balance(invoice) == Decimal('48.5')
    _refund_answer(paid, django_capture_on_commit_callbacks, **_split(1000, 0))
    assert sum(entry[BANK] for entry in _entries(paid).values()) == 43.0
    assert _balance(invoice) == Decimal('58.5')
    _agrees(paid)


def _unposted():
    return [f for f in check_balances(scope=('cash',))['findings'] if f['check'] == 'cash.refund_not_posted']


def test_a_refund_with_no_entry_is_reported_until_it_is_posted(paid, django_capture_on_commit_callbacks):
    """One recorded before this rule, by a process that stopped."""
    _refund_answer(paid, django_capture_on_commit_callbacks, **_split(5000, 150))
    assert _unposted() == []
    GlJournal.objects.filter(source_model='cash', source_id=paid.pk).exclude(event_id='').delete()
    assert _entries(paid) == {'': OWN}
    [finding] = _unposted()
    assert finding['record_id'] == paid.pk and 'refund of 50.00' in finding['message']
    assert not check_balances(scope=('cash',))['balanced']
    run_command(SYS, 'unjournalize', 'cash', paid.pk, {'reason': 'as told'})
    assert _unposted() == [], 'a payment not posted owes the journal nothing yet'
    _journalize(paid)
    assert _unposted() == [] and len(_entries(paid)) == 2


def test_an_entry_that_is_refused_is_reported_too(paid, monkeypatch, django_capture_on_commit_callbacks):
    """The money went back, so the refund is kept; the Cash says its entry is not posted, and so does the check."""
    with monkeypatch.context() as broken:
        broken.setattr(refund_entry, 'post_refund_entry', _cannot)
        answer = _refund_answer(paid, django_capture_on_commit_callbacks, **_split(5000, 150))
    assert 'was not posted' in answer['message']
    assert [f['record_id'] for f in _unposted()] == [paid.pk]
