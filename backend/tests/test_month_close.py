"""Closing a month (Bill, 2026-12-20, Q426): "We should warn users trying to close a month about unapplied
cash records in both payables and receivables. If users proceed, the books should still balance but when
they apply them the dates will be in the next period." A closed month takes no new GL row; the close
record keeps the month as it stood; a close that fails closes nothing."""
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from django.db.models import Sum

from apps.accounts.models import GlJournal, Ledger
from apps.accounts.services import period_close
from apps.accounts.services.chart import role_account
from apps.accounts.services.journalize import journalize_adjustment, journalize_cash, journalize_invoice, journalize_receipt
from apps.accounts.services.period_close import (_period_range_ms, get_eom_status, is_period_closed, open_date,
                                                 reopen_period, run_eom_close, unapplied_cash)
from apps.core.models import Setting
from apps.core.services.door import Actor, Refused
from apps.core.services.verbs import run_command
from apps.docs.models import Document
from apps.orgs.models import OrgBase, Vendor
from apps.products.models import Item
from apps.transactions.models import Cash, Invoice, Receipt, ReceiptLine
from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice, unapply_cash_application
from apps.transactions.services.cash.cash_pending_receipt import apply_cash_to_receipt
from tests.helpers.auth import make_authenticated_client
from tests.test_customer_refund import (_gl, _invoice, _open, _owed, _refund, ar, bank, categories,  # noqa: F401
                                        customer, receivables)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]

NOW = datetime.now(timezone.utc)
THIS = (NOW.year, NOW.month)
LAST = (NOW.year - 1, 12) if NOW.month == 1 else (NOW.year, NOW.month - 1)
NEXT = (NOW.year + 1, 1) if NOW.month == 12 else (NOW.year, NOW.month + 1)


@pytest.fixture
def ap():
    return role_account('accounts_payable')


@pytest.fixture
def vendor():
    return Vendor.objects.create(company='Supplier')


def _dated(doc, month=LAST):
    """The document made on the 10th of the month."""
    type(doc).objects.filter(pk=doc.pk).update(dt_created=_period_range_ms(*month)[0] + 9 * 86_400_000)
    doc.refresh_from_db()
    return doc


def _bill(vendor, total=30.0):
    receipt = Receipt.objects.create(vendor_id=vendor.pk, terms='N30')
    ReceiptLine.objects.create(receipt=receipt, item={'description': 'Parts'}, quantity={'active': 1}, cost={'unit': total})
    receipt.refresh_from_db()
    return receipt


def _rows(month):
    start, end = _period_range_ms(*month)
    return list(GlJournal.objects.filter(dt_document__gte=start, dt_document__lt=end).order_by('pk')
                .values('pk', 'account', 'debit', 'credit', 'dt_document'))


def _gl_through(account, month):
    """The account's balance (debits less credits) at the end of the month; every month balances."""
    end = _period_range_ms(*month)[1]
    rows = GlJournal.objects.filter(dt_document__lt=end)
    whole = rows.aggregate(d=Sum('debit'), c=Sum('credit'))
    assert round(whole['d'] or 0, 2) == round(whole['c'] or 0, 2)
    net = rows.filter(account=account).aggregate(d=Sum('debit'), c=Sum('credit'))
    return round(float(net['d'] or 0) - float(net['c'] or 0), 2)


def _ledger(source):
    return round(float(Ledger.objects.filter(source=source).aggregate(t=Sum('value_available'))['t'] or 0), 2)


def _kept(result):
    """(receivables, payables) as the close record holds them: open documents and unapplied cash."""
    config = Document.objects.get(pk=result['document_id']).config
    aging, cash = config['aging'], config['unapplied_cash']
    return (round(aging['customers']['totals']['total'] - cash['receivables']['total'], 2),
            round(aging['vendors']['totals']['total'] + cash['payables']['total'], 2))


def _noted(doc):
    doc.refresh_from_db()
    return [e['mgs'] for e in (doc.comments or {}).get('process', []) if e.get('source') == 'period-close']


def _post(client, action, **params):
    return client.post('/wcapi/_manage/', {'action': action, 'params': params}, format='json')


def test_a_cycle_across_two_months(customer, vendor, ar, ap, bank):
    """Cash waits, the month closes with a warning, the cash is applied: both months balance and the
    closed one stays as it was."""
    invoice = _dated(_invoice(customer, 80.0))
    paid = _dated(Cash.objects.create(customer_id=customer.pk, amount=Decimal('60.00'), method='check', status='complete'))
    both = _dated(_refund(customer, vendor_id=vendor.pk))                  # a refund, later used on a bill
    bill = _dated(_bill(vendor))
    journalize_invoice(invoice.pk), journalize_cash(paid.pk), journalize_cash(both.pk)
    assert not journalize_receipt(bill.pk).get('error')
    with pytest.raises(Refused, match='not applied yet: receivables 2 .10.00.'):
        run_eom_close(*LAST)
    closed = run_eom_close(*LAST, proceed=True)
    rows, live = _rows(LAST), OrgBase.objects.get(pk=customer.pk).financial
    record = Document.objects.get(pk=closed['document_id']).config
    assert closed['gl_balanced'] and _kept(closed) == (70.0, 30.0) == (_gl_through(ar, LAST), -_gl_through(ap, LAST))
    assert (_ledger('AR'), _ledger('AP')) == (70.0, 30.0)

    apply_cash_to_invoice(paid.pk, invoice.pk, 60)                         # on receivables already: no entry
    assert _rows(THIS) == []
    pending = apply_cash_to_receipt(both.pk, bill.pk, 30)['pending_id']    # receivables to payables
    assert len(_rows(THIS)) == 2
    assert (_ledger('AR'), _ledger('AP')) == (40.0, 0.0) == (_gl_through(ar, THIS), -_gl_through(ap, THIS))

    assert _rows(LAST) == rows and (_gl_through(ar, LAST), _gl_through(ap, LAST)) == (70.0, -30.0)
    assert Document.objects.get(pk=closed['document_id']).config == record
    assert OrgBase.objects.get(pk=customer.pk).financial != live           # live aging follows today

    again = run_eom_close(*THIS, proceed=True)
    assert again['gl_balanced'] and _kept(again) == (40.0, 0.0)
    this = _rows(THIS)
    unapply_cash_application(pending, 'wrong bill')                        # both closed: the month after
    assert _rows(THIS) == this and _rows(LAST) == rows and len(_rows(NEXT)) == 2
    assert (_ledger('AR'), _ledger('AP')) == (70.0, 30.0) == (_gl_through(ar, NEXT), -_gl_through(ap, NEXT))


def test_every_entry_of_a_closed_month_goes_to_the_next_open_one(customer, ar):
    """First posted late, unjournalized, posted again: the dates, and one note an entry on the record."""
    posted, late = _dated(_invoice(customer, 20.0)), _dated(_invoice(customer, 35.0))
    journalize_invoice(posted.pk)
    run_eom_close(*LAST)
    rows = _rows(LAST)
    run_command(Actor.system(), 'journalize', 'invoice', late.pk, {})
    run_command(Actor.system(), 'unjournalize', 'invoice', posted.pk, {'reason': 'wrong price'})
    run_command(Actor.system(), 'journalize', 'invoice', posted.pk, {})
    assert _rows(LAST) == rows and {r['dt_document'] for r in _rows(THIS)} == {_period_range_ms(*LAST)[1]}
    assert _gl_through(ar, THIS) == 55.0 and _gl_through(ar, LAST) == 20.0
    last = f'{datetime(*LAST, 1):%B %Y}'
    assert len(_noted(late)) == 1 and len(_noted(posted)) == 2
    assert f'{NOW:%B %Y}, the next open month: {last}, where it belongs, is closed' in _noted(late)[0]
    assert [e['source'] for e in posted.comments['process']][-4:] == [
        'period-close', 'unjournalize', 'period-close', 'journalize']
    run_command(Actor.system(), 'unjournalize', 'invoice', posted.pk, {'reason': 'again'})
    assert len(_noted(posted)) == 2                                        # it reverses rows of the open month
    run_command(Actor.system(), 'journalize', 'invoice', posted.pk, {})
    assert len(_noted(posted)) == 3


def test_an_entry_with_no_document_moves_too(chart_of_accounts):
    item = Item.objects.create(ida='counted', name='Counted')
    run_eom_close(*THIS)
    assert journalize_adjustment(item.pk, Decimal('-1'), Decimal('5'))['created'] == 2
    assert _rows(THIS) == [] and len(_rows(NEXT)) == 2 and len(_noted(item)) == 1


def test_open_date_skips_every_closed_month():
    at = _period_range_ms(2025, 11)[0] + 5
    assert open_date(at) == at
    for period in ('2025-11', '2025-12'):
        closed = Document.objects.create(name='EOM', target_model='eom_close', config={'period': period})
    assert open_date(at) == _period_range_ms(2026, 1)[0]
    closed.config = {**closed.config, 'reopened': True}
    closed.save()
    assert open_date(at) == _period_range_ms(2025, 12)[0]


def test_the_warning_comes_first_and_the_record_keeps_the_list(customer, vendor):
    client = make_authenticated_client()
    month = dict(zip(('period_year', 'period_month'), LAST))
    paid = _dated(Cash.objects.create(customer_id=customer.pk, amount=Decimal('20.00'), method='check'))
    back = _dated(_refund(customer, '-5.00'))
    nobody = _dated(Cash.objects.create(amount=Decimal('7.00'), method='cash'))
    sent = _dated(Cash.objects.create(vendor_id=vendor.pk, amount=Decimal('-40.00'), method='check', category='prepayment'))
    _dated(Cash.objects.create(vendor_id=vendor.pk, amount=Decimal('-9.00'), method='check', category='Travel'))
    Cash.objects.create(customer_id=customer.pk, amount=Decimal('99.00'), method='check')       # made this month

    shown = _post(client, 'get_eom_status', **month).json()['data']
    assert shown['closed'] is False and 'receivables 3 (22.00), payables 1 (-40.00)' in shown['warning']
    asked = _post(client, 'run_eom_close', **month)
    assert asked.status_code == 409 and asked.json()['error']['code'] == 'unapplied_cash'
    listed = asked.json()['error']['details']['unapplied_cash']
    assert listed == shown['unapplied_cash'] and not is_period_closed(*LAST)
    assert _post(client, 'run_eom_close', proceed='no', **month).status_code == 409

    owed, owing = listed['receivables'], listed['payables']
    assert (owed['count'], owed['total'], owing['count'], owing['total']) == (3, 22.0, 1, -40.0)
    assert [(p['model'], p['id'], p['total'], [c['id'] for c in p['cash']]) for p in owed['parties']] == [
        ('customer', customer.pk, 15.0, [paid.pk, back.pk]), ('', None, 7.0, [nobody.pk])]
    assert [(p['name'], [(c['path'], c['available']) for c in p['cash']]) for p in owing['parties']] == [
        ('Supplier', [(f'/cash/{sent.pk}', -40.0)])]

    done = _post(client, 'run_eom_close', proceed=True, **month)
    assert done.status_code == 200 and done.json()['data']['unapplied_cash'] == listed
    vendor_bill = _bill(vendor)
    apply_cash_to_receipt(sent.pk, vendor_bill.pk, 30)
    assert Document.objects.get(pk=done.json()['data']['document_id']).config['unapplied_cash'] == listed


def test_nothing_unapplied_asks_nothing(customer):
    _dated(_invoice(customer, 20.0))
    assert run_eom_close(*LAST)['warning'] == '' and get_eom_status(*LAST)['closed'] is True


@pytest.mark.parametrize('step', ['month_end_aging', '_verify_gl_balance', '_generate_period_summary', 'record', 'lock'])
def test_a_close_that_half_fails_closes_nothing(customer, step, monkeypatch):
    invoice = _dated(_invoice(customer, 20.0))
    journalize_invoice(invoice.pk)

    def broken(*a, **k):
        raise RuntimeError('the disk is full')
    if step == 'record':
        monkeypatch.setattr(Document, 'save', broken)
    elif step == 'lock':
        real = period_close._lock_period_transactions
        monkeypatch.setattr(period_close, '_lock_period_transactions', lambda *a: (real(*a), broken()))
    else:
        monkeypatch.setattr(period_close, step, broken)
    answer = _post(make_authenticated_client(), 'run_eom_close', period_year=LAST[0], period_month=LAST[1])
    assert answer.status_code == 500 and 'the disk is full' in answer.json()['message']
    invoice.refresh_from_db()
    assert 'eom' not in invoice.metadata and not is_period_closed(*LAST)


def test_the_mark_follows_the_gl_month_and_reopening_takes_it_off(customer, django_user_model):
    """A document of a closed month posted after it is in the later month's GL, so that close marks it."""
    by = django_user_model.objects.create(email='closer@example.com').pk
    first, late = _dated(_invoice(customer, 20.0)), _dated(_invoice(customer, 35.0))
    journalize_invoice(first.pk)
    assert run_eom_close(*LAST)['transactions_locked'] == 1
    journalize_invoice(late.pk)
    assert run_eom_close(*THIS)['transactions_locked'] == 1

    def marks():
        return [Invoice.objects.get(pk=i.pk).metadata['eom'].get('period_locked') for i in (first, late)]
    assert marks() == ['%d-%02d' % LAST, '%d-%02d' % THIS]
    assert reopen_period(*LAST, contact_id=by, reason='a late bill')['transactions_unlocked'] == 1
    assert marks() == [None, '%d-%02d' % THIS] and not is_period_closed(*LAST) and is_period_closed(*THIS)
    with pytest.raises(ValueError, match='is not closed'):
        reopen_period(*LAST, contact_id=by, reason='again')


def test_a_refund_paid_as_an_expense(customer, ar, bank):
    """Bill, 2026-12-20: "it can also be accomplished writing a check against a refund expense account. It
    just does not return the inventory". The category the list would need, with its own account."""
    cash_model = Setting.objects.get(purpose='wc:model', parent_model='cash')
    lists = cash_model.config['selectlists']
    assert not [c for c in lists['category'] if c['expense']], 'the shipped list has no expense category'
    lists['category'].append({'label': 'Refund, nothing returned', 'value': 'refund-expense', 'expense': True,
                              'gl_account': '4910-sales_returns'})
    cash_model.save()
    item = Item.objects.create(ida='sold', name='Sold')
    before = (Item.objects.filter(pk=item.pk).values().get(), _owed(customer))
    cash = _dated(_refund(customer, category='refund-expense'))
    journalize_cash(cash.pk)
    assert _gl(cash) == {'4910-sales_returns': 50.0, bank: -50.0}
    assert (Item.objects.filter(pk=item.pk).values().get(), _owed(customer)) == before and _owed(customer) == 0
    assert unapplied_cash(*LAST)['receivables']['count'] == unapplied_cash(*LAST)['payables']['count'] == 0
    assert run_eom_close(*LAST)['warning'] == ''

    other = _dated(_refund(customer, category='refund'))                   # the receivables method is listed
    journalize_cash(other.pk)
    assert _gl(other)[ar] == 50.0 and unapplied_cash(*LAST)['receivables']['total'] == -50.0
