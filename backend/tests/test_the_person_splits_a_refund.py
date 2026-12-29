"""Q819 (Bill, 2026-12-28: the split "requires user input"): a partial refund of a payment that carried a card surcharge
says how much is the customer's money and how much is surcharge. The form shows both in proportion; the server checks."""
from decimal import Decimal

import pytest
import requests

from apps.core.services.balance_checker import check_balances
from apps.core.services.door import Actor, Refused
from apps.core.services.verbs import run_command
from apps.transactions.models import Cash
from tests.test_a_card_payment_goes_through_the_door import dual_pricing  # noqa: F401
from tests.test_a_gl_entry_balances_or_is_not_posted import surcharged  # noqa: F401
from tests.test_cash_commands import (_balance, _pay, _payservice_cash, _refund_answer, _spreedly, gateway,  # noqa: F401
                                      invoice)
from tests.test_migrations_on_a_used_database import _migrate

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]
SYS = Actor.system()


def _split(amount, surcharge):
    return {'amount_cents': amount, 'money_cents': amount - surcharge, 'surcharge_cents': surcharge}


def _preview(cash, **data):
    return run_command(SYS, 'refund_preview', 'cash', cash.pk, data)


def _agrees(cash):
    assert not [f for f in check_balances(scope=('cash',))['findings'] if f"cash {cash.pk} " in f['message']]


@pytest.mark.parametrize('refunds, open_again', [
    ([_split(5000, 0)], '50'), ([_split(5000, 169)], '48.31'), ([_split(5000, 350)], '46.5'), ([_split(350, 350)], '0'),
    ([_split(5000, 0), _split(5000, 100)], '99'), ([_split(5000, 169), {}], '100'), ([{}], '100'),
    ([_split(10000, 0), {}], '100'), ([_split(10350, 350)], '100'),
    ([_split(350, 350), {'amount_cents': 4000}], '40'), ([_split(10000, 0), {'amount_cents': 100}], '100')])
def test_the_invoice_opens_by_the_customers_part_of_it(
        surcharged, invoice, django_capture_on_commit_callbacks, refunds, open_again):  # noqa: F811
    for body in refunds:
        _refund_answer(surcharged, django_capture_on_commit_callbacks, **body)
    surcharged.refresh_from_db()
    assert _balance(invoice) == Decimal(open_again) and surcharged.available == 0
    assert all(r['reversed'] for r in surcharged.metadata['refunds'])
    _agrees(surcharged)


@pytest.mark.parametrize('body, code, says', [
    ({'amount_cents': 5000}, 'refund_split_required', 'in proportion it is 48.31 and 1.69'),
    ({'amount_cents': 5000, 'surcharge_cents': 169}, 'refund_split_required', 'money_cents and surcharge_cents'),
    ({**_split(5000, 169), 'money_cents': 5000}, 'refund_split', '50.00 of the customer.s money and 1.69 of surcharge make 51.69'),
    (_split(5000, 351), 'refund_split', '3.51 was asked from the surcharge, which has 3.50 left'),
    (_split(5000, -1), 'refund_split', '-0.01 was asked from the surcharge'),
    (_split(10100, 0), 'refund_split', '101.00 was asked from the customer.s money, which has 100.00 left'),
    ({**_split(5000, 169), 'surcharge_cents': '1.69'}, 'refund_amount', 'whole number of cents')])
def test_a_split_that_is_missing_or_cannot_be_is_refused_and_nothing_is_sent(
        surcharged, gateway, django_capture_on_commit_callbacks, body, code, says):  # noqa: F811
    with pytest.raises(Refused, match=says) as refused:
        _refund_answer(surcharged, django_capture_on_commit_callbacks, **body)
    assert refused.value.code == code and 'Nothing was refunded' in refused.value.message and gateway.refunds == []
    surcharged.refresh_from_db()
    assert surcharged.status == 'complete' and 'refund_asked' not in surcharged.metadata


def test_no_part_gives_more_than_an_earlier_refund_left_it(surcharged, django_capture_on_commit_callbacks):  # noqa: F811
    _refund_answer(surcharged, django_capture_on_commit_callbacks, **_split(5000, 200))
    with pytest.raises(Refused, match='1.51 was asked from the surcharge, which has 1.50 left'):
        _refund_answer(surcharged, django_capture_on_commit_callbacks, **_split(2000, 151))


def test_the_form_is_shown_the_parts_in_proportion(surcharged, django_capture_on_commit_callbacks):  # noqa: F811
    before = Cash.objects.filter(pk=surcharged.pk).values().get()
    assert _preview(surcharged) == {'left': 103.5, 'refund': 103.5, 'money': 100.0, 'surcharge': 3.5, 'choose': False}
    assert _preview(surcharged, amount_cents=5000) == {
        'left': 103.5, 'refund': 50.0, 'money': 48.31, 'surcharge': 1.69, 'choose': True}
    assert Cash.objects.filter(pk=surcharged.pk).values().get() == before
    _refund_answer(surcharged, django_capture_on_commit_callbacks, **_split(5000, 350))
    assert _preview(surcharged, amount_cents=2000) == {
        'left': 53.5, 'refund': 20.0, 'money': 20.0, 'surcharge': 0.0, 'choose': False}
    with pytest.raises(Refused, match='53.50 left'):
        _preview(surcharged, amount_cents=5351)


def test_a_payment_without_a_surcharge_has_no_split(invoice, gateway, django_capture_on_commit_callbacks):  # noqa: F811
    cash = _payservice_cash(invoice)
    _pay(cash, django_capture_on_commit_callbacks)
    assert _preview(cash, amount_cents=4000) == {'left': 100.0, 'refund': 40.0, 'money': 40.0, 'surcharge': 0.0, 'choose': False}
    with pytest.raises(Refused, match='the surcharge, which has 0.00 left'):
        _refund_answer(cash, django_capture_on_commit_callbacks, **_split(4000, 1))
    _refund_answer(cash, django_capture_on_commit_callbacks, amount_cents=4000)
    cash.refresh_from_db()
    assert _balance(invoice) == Decimal('40') and cash.metadata['refunds'][0]['surcharge_cents'] == 0


def test_the_split_is_kept_until_a_person_settles_the_refund(
        surcharged, invoice, monkeypatch, django_capture_on_commit_callbacks):  # noqa: F811
    _spreedly(monkeypatch, {'credit': requests.Timeout('none')})
    _refund_answer(surcharged, django_capture_on_commit_callbacks, **_split(5000, 300))
    surcharged.refresh_from_db()
    assert surcharged.status == 'refund-unknown' and surcharged.metadata['refund_asked']['surcharge_cents'] == 300
    run_command(SYS, 'settle_refund', 'cash', surcharged.pk, {'outcome': 'refunded'})
    surcharged.refresh_from_db()
    assert surcharged.metadata['refunds'][0]['surcharge_cents'] == 300 and _balance(invoice) == Decimal('47')
    _agrees(surcharged)


# ── transactions 0090: the refunds made before it was asked ───────────

SAYS_PART = '0090_a_refund_says_its_surcharge_part'
FEES = [{'type': 'dual-pricing-surcharge', 'amount': 3.5}]


@pytest.mark.parametrize('fees, amounts, parts', [
    (FEES, [10350], [350]), (FEES, [5000, 5350], [350, 0]), (FEES, [200, 300, 100], [200, 150, 0]),
    ([], [5000], [0]), (None, [5000], [0]), ([{'type': 'other'}], [5000], [0])])
def test_0090_an_older_refund_took_the_surcharge_first(capsys, fees, amounts, parts):
    cash = Cash.objects.create(type='cash-in', amount=Decimal('103.50'), method='card')
    held = {'refunds': [{'event_id': f'r{n}', 'amount_cents': c, 'reversed': True} for n, c in enumerate(amounts)],
            'processing_fees': fees}
    Cash.objects.filter(pk=cash.pk).update(metadata=held, fee_amount=Decimal('3.50'))
    _migrate('transactions', SAYS_PART)
    assert f'{len(amounts)} of {len(amounts)} card refunds' in capsys.readouterr().out
    after = Cash.objects.values_list('metadata', flat=True).get(pk=cash.pk)
    assert [r.pop('surcharge_cents') for r in after['refunds']] == parts and after == held
    _migrate('transactions', SAYS_PART)
    assert f'0 of {len(amounts)} card refunds' in capsys.readouterr().out


def test_0090_leaves_what_it_does_not_know_and_says_nothing_of_no_refunds(capsys):
    cash = Cash.objects.create(type='cash-in', amount=5, method='card')
    for held in ({'refunds': 'x'}, {'refunds': [None]}, {'refunds': []}, {}):
        Cash.objects.filter(pk=cash.pk).update(metadata=held)
        _migrate('transactions', SAYS_PART)
        assert Cash.objects.values_list('metadata', flat=True).get(pk=cash.pk) == held
    assert capsys.readouterr().out == ''
