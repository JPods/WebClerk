"""Q814 (Bill, 2026-12-28: "post with the refund."): a refund of a posted payment posts its own journal entry when it is
recorded; a payment not posted yet posts it with its own when it is journalized; unjournalizing takes both back."""
from collections import Counter
from datetime import datetime

import pytest
import requests

from apps.accounts.models import GlJournal
from apps.accounts.services import refund_entry
from apps.accounts.services.cash_out_moves import _standing
from apps.core.services.balance_checker import check_balances
from apps.core.services.door import Actor, Refused
from apps.core.services.verbs import run_command
from tests.test_a_card_payment_goes_through_the_door import dual_pricing  # noqa: F401
from tests.test_a_gl_entry_balances_or_is_not_posted import surcharged  # noqa: F401
from tests.test_cash_commands import (_balance, _pay, _payservice_cash, _refund_answer, _spreedly, gateway,  # noqa: F401
                                      invoice)
from tests.test_the_person_splits_a_refund import _split

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]
SYS = Actor.system()
BANK, AR, INCOME = '1000-cash', '1100-accounts_receivable', '4900-miscellaneous_income'


@pytest.fixture
def plain(invoice, gateway, django_capture_on_commit_callbacks):  # noqa: F811
    cash = _payservice_cash(invoice)
    _pay(cash, django_capture_on_commit_callbacks)
    cash.refresh_from_db()
    return cash


def _entries(cash):
    """{event: {account: debits less credits}} of what stands; '' is the payment's own entry. Each balances."""
    out = {}
    for row in _standing(cash.pk):
        entry = out.setdefault(row.event_id or '', Counter())
        entry[row.account] = round(entry[row.account] + (row.debit or 0) - (row.credit or 0), 2)
    assert all(round(sum(entry.values()), 2) == 0 for entry in out.values())
    return out


def _agrees(cash):
    found = check_balances(scope=('cash', 'gl'))['findings']
    assert not [f for f in found if f['check'].startswith('gl.') or f"cash {cash.pk} " in f['message']], found


def _journalize(cash):
    return run_command(SYS, 'journalize', 'cash', cash.pk, {})


PLAIN = {'': {BANK: 100.0, AR: -100.0}}
CHARGED = {'': {BANK: 103.5, AR: -100.0, INCOME: -3.5}}
CASES = [
    ('plain', [{}], PLAIN, [{AR: 100.0, BANK: -100.0}]),
    ('plain', [{'amount_cents': 4000}], PLAIN, [{AR: 40.0, BANK: -40.0}]),
    ('plain', [{'amount_cents': 4000}, {'amount_cents': 2500}], PLAIN, [{AR: 40.0, BANK: -40.0}, {AR: 25.0, BANK: -25.0}]),
    ('surcharged', [{}], CHARGED, [{AR: 100.0, INCOME: 3.5, BANK: -103.5}]),
    ('surcharged', [_split(5000, 169), {}], CHARGED,
     [{AR: 48.31, INCOME: 1.69, BANK: -50.0}, {AR: 51.69, INCOME: 1.81, BANK: -53.5}]),
    ('surcharged', [_split(5000, 0)], CHARGED, [{AR: 50.0, BANK: -50.0}]),
    ('surcharged', [_split(350, 350)], CHARGED, [{INCOME: 3.5, BANK: -3.5}])]


@pytest.mark.parametrize('posted_first', [True, False])
@pytest.mark.parametrize('which, refunds, own, expected', CASES)
def test_each_refund_has_its_entry_whenever_the_payment_posts(
        request, invoice, gateway, django_capture_on_commit_callbacks, which, refunds, own, expected, posted_first):  # noqa: F811
    cash = request.getfixturevalue(which)
    if posted_first:
        _journalize(cash)
    for n, body in enumerate(refunds, 1):
        _refund_answer(cash, django_capture_on_commit_callbacks, **body)
        assert len(_entries(cash)) == (n + 1 if posted_first else 0)
        _agrees(cash)
    if not posted_first:
        _journalize(cash)
    cash.refresh_from_db()
    events = [r['event_id'] for r in cash.metadata['refunds']]
    assert _entries(cash) == {**own, **dict(zip(events, expected))}
    _agrees(cash)

    # Unjournalizing takes the refunds' entries with it, and journalizing again posts them all, once.
    run_command(SYS, 'unjournalize', 'cash', cash.pk, {'reason': 'zz'})
    assert _entries(cash) == {}
    _agrees(cash)
    _journalize(cash)
    assert _entries(cash) == {**own, **dict(zip(events, expected))}
    _agrees(cash)


def test_the_entry_carries_the_day_of_the_refund_and_posts_once(plain, django_capture_on_commit_callbacks):
    _journalize(plain)
    _refund_answer(plain, django_capture_on_commit_callbacks)
    plain.refresh_from_db()
    [refund] = plain.metadata['refunds']
    rows = GlJournal.objects.filter(source_model='cash', source_id=plain.pk, event_id=refund['event_id'])
    assert {r.dt_document for r in rows} == {int(datetime.fromisoformat(refund['dt']).timestamp() * 1000)}
    assert refund_entry.post_refund_entry(plain, refund) == [] and rows.count() == 2


@pytest.mark.parametrize('outcome', ['refunded', 'not-refunded'])
def test_a_refund_of_unknown_outcome_posts_when_a_person_says_it_was_refunded(
        surcharged, monkeypatch, django_capture_on_commit_callbacks, outcome):  # noqa: F811
    _journalize(surcharged)
    _spreedly(monkeypatch, {'credit': requests.Timeout('none')})
    _refund_answer(surcharged, django_capture_on_commit_callbacks, **_split(5000, 169))
    assert _entries(surcharged) == CHARGED
    run_command(SYS, 'settle_refund', 'cash', surcharged.pk, {'outcome': outcome})
    posted = [e for name, e in _entries(surcharged).items() if name]
    assert posted == ([{AR: 48.31, INCOME: 1.69, BANK: -50.0}] if outcome == 'refunded' else [])
    _agrees(surcharged)


def test_a_declined_refund_posts_nothing(plain, monkeypatch, django_capture_on_commit_callbacks):
    _journalize(plain)
    no = (422, {'transaction': {'succeeded': False, 'state': 'gateway_processing_failed'}, 'errors': [{'message': 'no'}]})
    _spreedly(monkeypatch, {'void': no, 'credit': no})
    _refund_answer(plain, django_capture_on_commit_callbacks)
    assert _entries(plain) == PLAIN


def test_money_that_is_on_no_invoice_posts_the_same_entry(plain, invoice, django_capture_on_commit_callbacks):  # noqa: F811
    _journalize(plain)
    [application] = run_command(SYS, 'applied', 'cash', plain.pk, {})['applications']
    run_command(SYS, 'unapply', 'cash', plain.pk, {'application': application['application'], 'reason': 'zz'})
    _refund_answer(plain, django_capture_on_commit_callbacks, amount_cents=4000)
    assert [e for name, e in _entries(plain).items() if name] == [{AR: 40.0, BANK: -40.0}]
    plain.refresh_from_db()
    assert plain.available == 60 and _balance(invoice) == 100
    _agrees(plain)


def _cannot(*args, **kwargs):
    raise ValueError('zz no such account.')


def test_a_refund_that_cannot_post_is_kept_and_the_person_is_told(plain, monkeypatch, django_capture_on_commit_callbacks):
    _journalize(plain)
    with monkeypatch.context() as broken:
        broken.setattr(refund_entry, 'post_refund_entry', _cannot)
        answer = _refund_answer(plain, django_capture_on_commit_callbacks)
    plain.refresh_from_db()
    assert plain.status == 'refunded' and plain.metadata['refunds'][0]['reversed']
    assert 'was not posted: zz no such account.' in answer['message'] == plain.comments['process'][-1]['mgs']
    run_command(SYS, 'unjournalize', 'cash', plain.pk, {'reason': 'as told'})
    _journalize(plain)
    assert len(_entries(plain)) == 2


def test_a_settled_refund_that_cannot_post_is_not_recorded(plain, monkeypatch, django_capture_on_commit_callbacks):
    _journalize(plain)
    _spreedly(monkeypatch, {'void': requests.Timeout('none')})
    _refund_answer(plain, django_capture_on_commit_callbacks)
    monkeypatch.setattr(refund_entry, 'post_refund_entry', _cannot)
    with pytest.raises(Refused, match='Nothing was recorded.*zz no such account') as refused:
        run_command(SYS, 'settle_refund', 'cash', plain.pk, {'outcome': 'refunded'})
    assert refused.value.code == 'refund_not_posted'
    plain.refresh_from_db()
    assert plain.status == 'refund-unknown' and not plain.metadata.get('refunds')
