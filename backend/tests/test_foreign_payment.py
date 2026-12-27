"""A foreign payment worth more or less than its invoice posts the difference to the exchange
difference account against cash, in the payment's own entry (Bill, 2026-12-18, Q311)."""
from decimal import Decimal

import pytest

from apps.accounts.models import Erosion, GlJournal
from apps.accounts.services.journalize import journalize_cash
from apps.transactions.models import Cash, Invoice

pytestmark = pytest.mark.django_db


@pytest.fixture
def rates(chart_of_accounts):
    """set(EUR=0.90): today's rates, base to foreign."""
    from apps.core.models import Setting

    def put(**now):
        profile = Setting.objects.get(purpose='wc:company_profile')
        profile.config = {**profile.config, 'exchange_rates': {
            'base_currency': 'USD', 'rates': {c: {'rate': r} for c, r in now.items()}}}
        profile.save()
    return put


def _invoice(rate=0.92, currency='EUR'):
    return Invoice.objects.create(finance={'exchange_rate': rate, 'exchange_currency': currency})


def _paid(invoice, amount='100.00', **kw):
    return Cash.objects.create(amount=Decimal(amount), invoice=invoice, status='complete', **kw)


def _rows(cash):
    return [(r.account, r.debit and Decimal(str(r.debit)), r.credit and Decimal(str(r.credit)))
            for r in GlJournal.objects.filter(source_model='cash', source_id=cash.pk).order_by('pk')]


def _balanced(rows):
    return sum(d or 0 for _a, d, _c in rows) == sum(c or 0 for _a, _d, c in rows)


def test_a_gain_debits_cash_and_credits_the_exchange_difference(rates, chart_of_accounts):
    """100.00 invoiced at 0.92 is EUR 92.00; at 0.90 that is worth 102.22."""
    rates(EUR=0.90)
    cash = _paid(_invoice())
    result = journalize_cash(cash.pk)
    bank, ar, fx = (chart_of_accounts[r] for r in ('undeposited_funds', 'accounts_receivable', 'fx_gain_loss'))
    assert _rows(cash) == [(bank, Decimal('100'), None), (ar, None, Decimal('100')),
                           (bank, Decimal('2.22'), None), (fx, None, Decimal('2.22'))]
    assert len(set(GlJournal.objects.filter(source_id=cash.pk).values_list('ida', flat=True))) == 1
    assert result['fx']['direction'] == 'gain' and result['created'] == 4
    cash.refresh_from_db()
    assert cash.dt_journaled and cash.metadata['fx']['amount'] == 2.22
    assert not Erosion.objects.filter(category='fx-loss').exists()


def test_a_loss_debits_the_exchange_difference_and_credits_cash(rates, chart_of_accounts):
    """EUR 92.00 at 0.95 is worth 96.84."""
    rates(EUR=0.95)
    cash = _paid(_invoice())
    journalize_cash(cash.pk)
    bank, ar, fx = (chart_of_accounts[r] for r in ('undeposited_funds', 'accounts_receivable', 'fx_gain_loss'))
    assert _rows(cash) == [(bank, Decimal('100'), None), (ar, None, Decimal('100')),
                           (fx, Decimal('3.16'), None), (bank, None, Decimal('3.16'))]
    assert Erosion.objects.get(category='fx-loss', source_id=cash.pk).amount == Decimal('3.16')


def test_the_journalize_command_and_its_preview_show_the_same_entry(rates):
    from apps.core.services.door import Actor
    from apps.core.services.verbs import run_command
    rates(EUR=0.90)
    cash = _paid(_invoice())
    preview = run_command(Actor.system(), 'journal_preview', 'cash', cash.pk, {})
    assert preview['balanced'] and preview['debits'] == 102.22 and not _rows(cash)
    run_command(Actor.system(), 'journalize', 'cash', cash.pk, {})
    assert len(_rows(cash)) == 4 and _balanced(_rows(cash))


def test_reversed_and_posted_again_at_a_new_rate_stands_once(rates):
    from apps.accounts.services.ledger_balance import reverse_gl_entries
    rates(EUR=0.95)
    cash = _paid(_invoice())
    journalize_cash(cash.pk)
    assert reverse_gl_entries(cash) == 4
    rates(EUR=0.90)
    journalize_cash(cash.pk)
    assert not Erosion.objects.filter(category='fx-loss', source_id=cash.pk).exists()
    standing = GlJournal.objects.filter(source_id=cash.pk, source_model__startswith='cash')
    assert _balanced([(r.account, Decimal(str(r.debit or 0)), Decimal(str(r.credit or 0))) for r in standing])


@pytest.mark.parametrize('invoice, kw', [
    (dict(rate=0.90), {}),                          # the rate has not moved
    (dict(rate=1, currency=''), {}),                # home currency
    (dict(), {'method': 'small-balance'}),          # an adjustment is not money
])
def test_nothing_is_added_when_there_is_no_difference(rates, invoice, kw):
    rates(EUR=0.90)
    cash = _paid(_invoice(**invoice), **kw)
    journalize_cash(cash.pk)
    assert len(_rows(cash)) == 2


def test_a_payment_over_two_invoices_uses_each_ones_rate_and_share(rates, chart_of_accounts):
    from apps.core.models import Pending
    rates(EUR=0.90)
    a, b = _invoice(0.92), _invoice(0.88)
    cash = Cash.objects.create(amount=Decimal('100.00'), status='complete')
    for inv, share in ((a, 60.0), (b, 40.0)):
        Pending.objects.create(model_name='cash', record_id=str(cash.pk), purpose='cash-application', dt_processed=1,
                               changes={'cash_id': cash.pk, 'invoice_id': inv.pk, 'amount': share, 'state': 'applied'})
    journalize_cash(cash.pk)
    # 60 x .92/.90 - 60 = 1.33 gain; 40 x .88/.90 - 40 = 0.89 loss
    assert _rows(cash)[2:] == [(chart_of_accounts['undeposited_funds'], Decimal('0.44'), None),
                               (chart_of_accounts['fx_gain_loss'], None, Decimal('0.44'))]


def test_without_todays_rate_it_does_not_post_and_says_so(rates):
    rates()
    cash = _paid(_invoice())
    result = journalize_cash(cash.pk)
    assert 'EUR' in result['error'] and not _rows(cash)
    cash.refresh_from_db()
    assert not cash.dt_journaled


def test_a_rate_is_kept_in_the_company_profile_and_stamped_on_a_document(rates):
    from apps.accounts.services.exchange_rates import NoRate, capture_rate, get_rate, set_rate
    from apps.core.models import Setting
    rates()
    set_rate('eur', 0.91)
    held = Setting.objects.get(purpose='wc:company_profile').config['exchange_rates']
    assert held['rates']['EUR']['rate'] == 0.91 and held['base_currency'] == 'USD'
    assert not Setting.objects.filter(purpose='wc:exchange_rates').exists()
    assert (get_rate('USD'), get_rate('EUR'), get_rate('JPY')) == (1, Decimal('0.91'), None)
    invoice = Invoice.objects.create()
    assert capture_rate('EUR', invoice) == 0.91
    invoice.refresh_from_db()
    assert (invoice.finance['exchange_rate'], invoice.finance['exchange_currency']) == (0.91, 'EUR')
    with pytest.raises(NoRate, match='No exchange rate for JPY. Enter it in the company profile'):
        capture_rate('JPY', invoice)
    with pytest.raises(NoRate, match='must be above zero'):
        set_rate('EUR', 0)


def test_with_no_company_profile_it_says_so_and_loses_nothing(chart_of_accounts):
    from apps.accounts.services.exchange_rates import NoRate, get_rate, set_rate
    from apps.core.models import Setting
    Setting.objects.filter(purpose='wc:company_profile').update(is_active=False)
    for ask in (lambda: get_rate('EUR'), lambda: set_rate('EUR', 0.9)):
        with pytest.raises(NoRate, match='no company profile'):
            ask()
