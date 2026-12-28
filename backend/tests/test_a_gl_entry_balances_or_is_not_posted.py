"""M1 (audit L2c-001): a card surcharge posts as income and is never the customer's money, and no entry whose debits
and credits differ is posted by anyone."""
import re
from decimal import Decimal
from pathlib import Path

import pytest

from apps.accounts.models import GlJournal, Ledger
from apps.accounts.services import journalize as posting
from apps.core.services import verbs
from apps.core.services.balance_checker import check_balances
from apps.core.services.door import Actor, Refused
from apps.core.services.verbs import run_command
from apps.transactions.models import Cash, Invoice
from tests.test_a_card_payment_goes_through_the_door import dual_pricing  # noqa: F401
from tests.test_cash_commands import _balance, _payservice_cash, _refund_answer, gateway, invoice  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]
SYS = Actor.system()


@pytest.fixture
def surcharged(invoice, gateway, dual_pricing, django_capture_on_commit_callbacks):  # noqa: F811
    """100.00 paid on the invoice and a surcharge of 3.50."""
    cash = _payservice_cash(invoice)
    with django_capture_on_commit_callbacks(execute=True):
        verbs.run(SYS, 'pay', 'cash', {'id': cash.pk, 'payment_method_token': 'pm-1', 'amount': '100.00', 'charged': 103.5})
    cash.refresh_from_db()
    assert (cash.amount, cash.fee_amount) == (Decimal('103.50'), Decimal('3.50'))
    return cash


def _rows(cash):
    return {(r.account, r.debit or 0, r.credit or 0) for r in GlJournal.objects.filter(source_model='cash', source_id=cash.pk)}


def test_the_surcharge_posts_as_income_beside_what_the_customer_paid(surcharged):
    run_command(SYS, 'journalize', 'cash', surcharged.pk, {})
    assert _rows(surcharged) == {('1000-cash', 103.5, 0), ('1100-accounts_receivable', 0, 100.0),
                                 ('4900-miscellaneous_income', 0, 3.5)}


def test_the_surcharge_is_never_available(surcharged):
    from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice
    assert surcharged.available == 0
    assert [v for v in Ledger.objects.filter(model_name='cash', parent_id=surcharged.pk).values_list('value_available', flat=True) if v] == []
    other = Invoice.objects.create(customer_id=surcharged.customer_id, status='open', totals={'total': 50.0, 'received': 0.0, 'balance': 50.0})
    with pytest.raises(ValueError, match='available'):
        apply_cash_to_invoice(surcharged.pk, other.pk, Decimal('3.50'))
    assert not [f for f in check_balances(scope=('cash',))['findings'] if f"cash {surcharged.pk} " in f['message']]


@pytest.mark.parametrize('cents, balance, available', [
    ([5000], '50', '0'), ([5000, 5000], '100', '0'), ([5000, 5350], '100', '0'), ([None], '100', '0'), ([10000, 350], '100', '0')])
def test_a_refund_gives_back_the_customers_money_first(surcharged, invoice, django_capture_on_commit_callbacks, cents, balance, available):  # noqa: F811
    for amount in cents:
        _refund_answer(surcharged, django_capture_on_commit_callbacks, **({'amount_cents': amount} if amount else {}))
    surcharged.refresh_from_db()
    assert _balance(invoice) == Decimal(balance) and surcharged.available == Decimal(available)
    assert all(r['reversed'] for r in surcharged.metadata['refunds'])


def test_a_fee_that_is_no_surcharge_stays_as_it_was(invoice):  # noqa: F811
    cash = Cash.objects.create(customer_id=invoice.customer_id, invoice_id=invoice.pk, amount=Decimal('60'), fee_amount=Decimal('2'),
                               method='check', status='complete', purpose='payment')
    assert cash.available == Decimal('60')
    run_command(SYS, 'journalize', 'cash', cash.pk, {})
    assert _rows(cash) == {('1000-cash', 60.0, 0), ('1100-accounts_receivable', 0, 60.0)}


def test_journalize_refuses_an_entry_that_does_not_balance(surcharged, monkeypatch):
    monkeypatch.setattr(posting, '_exchange_difference', lambda cash: None)
    real = posting.post
    monkeypatch.setattr(posting, 'post', lambda rows, **k: real([{**rows[0], 'debit': 104.0}, *rows[1:]], **k))
    with pytest.raises(Refused, match='Out of balance: debits 104.00 credits 103.50. Nothing was posted.'):
        run_command(SYS, 'journalize', 'cash', surcharged.pk, {})
    surcharged.refresh_from_db()
    assert not _rows(surcharged) and not surcharged.dt_journaled


def test_an_older_entry_out_of_balance_can_still_be_reversed_and_posted_right(surcharged):
    for account, side, amount in (('1000-cash', 'debit', 103.5), ('1100-accounts_receivable', 'credit', 103.5),
                                  ('4900-miscellaneous_income', 'credit', 3.5)):
        GlJournal.objects.create(ida='CJ-old', account=account, source='automation', type='general', source_id=surcharged.pk,
                                 source_model='cash', **{side: amount})
    Cash.objects.filter(pk=surcharged.pk).update(dt_journaled=1)
    run_command(SYS, 'unjournalize', 'cash', surcharged.pk, {'reason': 'posted out of balance'})
    run_command(SYS, 'journalize', 'cash', surcharged.pk, {})
    rows = GlJournal.objects.filter(source_id=surcharged.pk, source_model__startswith='cash')
    net = {}
    for r in rows:
        net[r.account] = net.get(r.account, 0) + (r.debit or 0) - (r.credit or 0)
    assert net == {'1000-cash': 103.5, '1100-accounts_receivable': -100.0, '4900-miscellaneous_income': -3.5}


def test_every_row_reaches_the_journal_through_the_one_posting_service():
    apps = Path(__file__).resolve().parent.parent / 'apps'
    writes = re.compile(r'GlJournal(\.objects\.(create|bulk_create|get_or_create|update_or_create))?\(')
    found = {str(p.relative_to(apps)) for p in apps.rglob('*.py') if 'migrations' not in p.parts and 'tests' not in p.parts
             and any(writes.search(line) and not line.startswith('class ') for line in p.read_text().splitlines())}
    assert found == {'accounts/services/gl_posting.py'}
