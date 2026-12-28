"""Closing the books through a date (Bill, 2026-12-20). "We should warn users trying to close a month about
unapplied cash records in both payables and receivables. If users proceed, the books should still balance
but when they apply them the dates will be in the next period." "In JPods construction companies their
accounting period is 1 week." A closed period takes no new GL row; its record keeps it as it stood; a close
that fails closes nothing."""
import importlib
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from django.apps import apps as dj_apps
from django.db.models import Sum

from apps.accounts.models import GlAccount, GlJournal, Ledger
from apps.accounts.services import period_close
from apps.accounts.services.chart import role_account
from apps.accounts.services.journalize import journalize_adjustment, journalize_cash, journalize_invoice, journalize_receipt
from apps.accounts.services.period_close import (close_period, closed_through, day_span, get_period_status, last_close,
                                                 open_date, reopen_period, suggestion, unapplied_cash)
from apps.core.models import Setting
from apps.core.services.door import Actor, Refused
from apps.core.services.verbs import run_command
from apps.docs.models import Document
from apps.orgs.models import OrgBase, Vendor
from apps.products.models import Item
from apps.transactions.models import Cash, Invoice, Receipt, ReceiptLine
from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice, unapply_cash_application
from apps.transactions.services.cash.cash_pending_receipt import apply_cash_to_receipt
from apps.transactions.services.time_sheet import company_day
from tests.helpers.auth import make_authenticated_client
from tests.test_customer_refund import (_gl, _invoice, _open, _owed, _refund, ar, bank, categories,  # noqa: F401
                                        customer, receivables)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]
DAY = 86_400_000


def _profile(**sections):
    """The company profile, with these sections of it changed."""
    company = Setting.objects.get(purpose='wc:company_profile')
    company.config = {**company.config, **{k: {**(company.config.get(k) or {}), **v} for k, v in sections.items()}}
    company.save()


@pytest.fixture(autouse=True)
def company():
    _profile(regional={'timezone': 'America/Chicago'}, accounting={'period': {'length': 'month', 'week_ends': 'sunday'}})


def _ago(days):
    """The company's day, so many days ago."""
    return company_day(period_close._now_ms()) - timedelta(days=days)


@pytest.fixture
def ap():
    return role_account('accounts_payable')


@pytest.fixture
def vendor():
    return Vendor.objects.create(company='Supplier')


def _dated(doc, days=20):
    """The document made at noon, so many days ago."""
    type(doc).objects.filter(pk=doc.pk).update(dt_created=day_span(_ago(days))[0] + DAY // 2)
    doc.refresh_from_db()
    return doc


def _posted(doc, days):
    """An invoice made so many days ago, in the GL."""
    assert journalize_invoice(_dated(doc, days).pk)['created']
    return doc


def _close(days, proceed=True):
    return close_period(_ago(days).isoformat(), 'closer@example.com', proceed)


def _bill(vendor, total=30.0):
    receipt = Receipt.objects.create(vendor_id=vendor.pk, terms='N30')
    ReceiptLine.objects.create(receipt=receipt, item={'description': 'Parts'}, quantity={'active': 1}, cost={'unit': total})
    receipt.refresh_from_db()
    return receipt


def _rows(closed):
    """The GL rows dated in a closed period."""
    return list(GlJournal.objects.filter(dt_document__gte=closed['dt_start'], dt_document__lte=closed['dt_through'])
                .order_by('pk').values('pk', 'account', 'debit', 'credit', 'dt_document'))


def _gl_through(account, moment):
    """The account's balance (debits less credits) at a moment; the whole GL balances there."""
    rows = GlJournal.objects.filter(dt_document__lte=moment)
    whole = rows.aggregate(d=Sum('debit'), c=Sum('credit'))
    assert round(whole['d'] or 0, 2) == round(whole['c'] or 0, 2)
    net = rows.filter(account=account).aggregate(d=Sum('debit'), c=Sum('credit'))
    return round(float(net['d'] or 0) - float(net['c'] or 0), 2)


def _ledger(source):
    return round(float(Ledger.objects.filter(source=source).aggregate(t=Sum('value_available'))['t'] or 0), 2)


def _kept(closed):
    """(receivables, payables) as the close record holds them: open documents and unapplied cash."""
    config = Document.objects.get(pk=closed['document_id']).config
    aging, cash = config['aging'], config['unapplied_cash']
    return (round(aging['customers']['totals']['total'] - cash['receivables']['total'], 2),
            round(aging['vendors']['totals']['total'] + cash['payables']['total'], 2))


def _noted(doc):
    doc.refresh_from_db()
    return [e['mgs'] for e in (doc.comments or {}).get('process', []) if e.get('source') == 'period-close']


def _post(client, action, **params):
    return client.post('/wcapi/_manage/', {'action': action, 'params': params}, format='json')


# ── which day ────────────────────────────────────────────────────────────────

def test_a_day_is_the_companys_and_a_moment_after_it_is_the_next_period(customer):
    """Its midnight to the next, in the company's zone, stored as UTC."""
    chicago = ZoneInfo('America/Chicago')
    assert day_span(date(2026, 7, 4)) == tuple(int(datetime(2026, 7, d, 5, tzinfo=ZoneInfo('UTC')).timestamp() * 1000) - less
                                               for d, less in ((4, 0), (5, 1)))
    first, last = day_span(date(2026, 11, 1))                              # clocks go back: a day of 25 hours
    assert last - first + 1 == 25 * 3_600_000 and datetime.fromtimestamp(last / 1000, chicago).hour == 23
    closed = _close(3)
    last = day_span(_ago(3))[1]
    assert closed['dt_through'] == closed_through() == last and closed['start_date'] is None
    assert (open_date(1), open_date(last), open_date(last + 1), open_date(last + 99)) == (last + 1, last + 1, last + 1, last + 99)
    _profile(regional={'timezone': 'Asia/Tokyo'})                          # the record keeps the moments it closed
    assert closed_through() == last


@pytest.mark.parametrize('length, today, last, suggested, usual', [
    ('month', '2027-01-04', None, '2026-12-31', '2027-01-31'),
    ('month', '2027-01-04', '2026-11-30', '2026-12-31', '2026-12-31'),
    ('month', '2027-01-04', '2026-12-31', '2027-01-03', '2027-01-31'),     # the month is not over: yesterday
    ('month', '2027-01-20', '2027-01-08', '2027-01-19', '2027-01-31'),     # a second close in the month
    ('month', '2027-01-04', '2027-01-03', '2027-01-04', '2027-01-31'),     # only today is left
    ('month', '2027-01-04', '2027-01-04', '2027-01-04', '2027-01-31'),     # the last one, again
    ('week', '2027-01-06', None, '2027-01-03', '2027-01-10'),
    ('week', '2027-01-06', '2026-12-27', '2027-01-03', '2027-01-03'),      # across the year end
    ('week', '2027-01-06', '2026-12-30', '2027-01-03', '2027-01-03'),      # a close midweek does not move the week
])
def test_the_next_date_to_close_through(monkeypatch, length, today, last, suggested, usual):
    _profile(accounting={'period': {'length': length, 'week_ends': 'sunday'}})
    monkeypatch.setattr(period_close, '_now_ms', lambda: day_span(date.fromisoformat(today))[0] + DAY // 2)
    if last:
        close_period(last)
    said = suggestion()
    assert (said['end_date'], said['usual_end']) == (suggested, usual)
    assert get_period_status()['period']['end_date'] == suggested


def test_the_profile_must_say_how_long_a_period_is():
    _profile(accounting={'period': {'length': 'week'}})
    with pytest.raises(Refused, match='does not say how long'):
        suggestion()


def test_a_date_that_cannot_be_closed(customer):
    for value, code in ((_ago(-1).isoformat(), 'end_date_future'), ('December', 'end_date'), ('', 'end_date')):
        with pytest.raises(Refused) as refused:
            close_period(value)
        assert refused.value.code == code
    _close(5)
    with pytest.raises(Refused, match='The books are closed through') as refused:
        _close(6)
    assert refused.value.code == 'already_closed' and Document.objects.filter(target_model='period_close').count() == 1


# ── closing again and again ──────────────────────────────────────────────────

def test_weeks_close_one_after_the_other_across_a_year_end(customer, monkeypatch):
    """Each document is in one week; the weeks meet, and together they are the whole GL."""
    monkeypatch.setattr(period_close, '_now_ms', lambda: day_span(date(2027, 1, 20))[0])
    ends = [date(2026, 12, 20) + timedelta(days=7 * n) for n in range(4)]
    for n, end in enumerate(ends):
        made = _invoice(customer, 10.0 * (n + 1))
        Invoice.objects.filter(pk=made.pk).update(dt_created=day_span(end)[1])                  # its last moment
        journalize_invoice(made.pk)
    closes = [close_period(end.isoformat(), proceed=True) for end in ends]
    assert [c['gl']['total_debits'] for c in closes] == [c['summary']['total_sales'] for c in closes] == [10, 20, 30, 40]
    assert [c['documents_marked'] for c in closes] == [1] * 4 and closes[0]['dt_start'] == 0
    assert all(b['dt_start'] == a['dt_through'] + 1 for a, b in zip(closes, closes[1:]))
    assert (closes[2]['start_date'], closes[2]['end_date']) == ('2026-12-28', '2027-01-03') and closed_through() == day_span(date(2027, 1, 10))[1]


def test_two_closes_in_a_month_and_the_second_again(customer):
    """Closing the last period again leaves one standing record, and it is the new one."""
    _posted(_invoice(customer, 10.0), 12)
    _posted(_invoice(customer, 20.0), 9)
    first, second = _close(11), _close(8)
    late = _dated(_invoice(customer, 35.0), 9)                             # made in it, entered after
    again = _close(8)
    assert again['closes_again'] == second['document_id'] and again['document_id'] != second['document_id']
    assert {k: again[k] for k in ('dt_start', 'dt_through')} == {k: second[k] for k in ('dt_start', 'dt_through')}
    assert (second['summary']['invoice_count'], again['summary']['invoice_count']) == (1, 2)
    assert again['gl'] == second['gl'] and again['documents_marked'] == second['documents_marked'] == 1
    status = {c['id']: c['status'] for c in get_period_status()['closes']}
    assert status == {first['document_id']: 'active', second['document_id']: 'superseded', again['document_id']: 'active'}
    assert last_close().pk == again['document_id'] and [d['id'] for d in again['not_journalized']['documents']] == [late.pk]


def test_reopening_takes_back_the_last_close_only(customer):
    one, two = _posted(_invoice(customer, 10.0), 12), _posted(_invoice(customer, 20.0), 9)
    _close(11), _close(8), _close(8)

    def marks():
        return [Invoice.objects.get(pk=i.pk).metadata['period_close'].get('end_date') for i in (one, two)]
    assert marks() == [_ago(11).isoformat(), _ago(8).isoformat()]
    with pytest.raises(Refused, match='Say why'):
        reopen_period('  ')
    done = reopen_period('a late bill', 'closer@example.com')
    assert (done['reopened'], done['closed_through']) == (_ago(8).isoformat(), _ago(11).isoformat())
    assert marks() == [_ago(11).isoformat(), None] and closed_through() == day_span(_ago(11))[1]
    assert Invoice.objects.get(pk=two.pk).metadata['period_close']['reopens'][0]['reason'] == 'a late bill'
    assert reopen_period('and the one before')['closed_through'] is None and closed_through() == 0
    with pytest.raises(Refused, match='No period is closed'):
        reopen_period('again')


# ── what closing does to the books ───────────────────────────────────────────

def test_a_cycle_across_two_periods(customer, vendor, ar, ap, bank):
    """Cash waits, the period closes with a warning, the cash is applied: both periods balance and the
    closed one stays as it was."""
    invoice = _dated(_invoice(customer, 80.0))
    paid = _dated(Cash.objects.create(customer_id=customer.pk, amount=Decimal('60.00'), method='check', status='complete'))
    both = _dated(_refund(customer, vendor_id=vendor.pk))                  # a refund, later used on a bill
    bill = _dated(_bill(vendor))
    journalize_invoice(invoice.pk), journalize_cash(paid.pk), journalize_cash(both.pk)
    assert not journalize_receipt(bill.pk).get('error')
    with pytest.raises(Refused, match='not applied yet: receivables 2 .10.00.'):
        _close(15, proceed=False)
    closed = _close(15)
    rows, live = _rows(closed), OrgBase.objects.get(pk=customer.pk).financial
    record, end = Document.objects.get(pk=closed['document_id']).config, closed['dt_through']
    assert closed['gl']['balanced'] and _kept(closed) == (70.0, 30.0) == (_gl_through(ar, end), -_gl_through(ap, end))
    assert (_ledger('AR'), _ledger('AP')) == (70.0, 30.0)

    apply_cash_to_invoice(paid.pk, invoice.pk, 60)                         # on receivables already: no entry
    assert GlJournal.objects.count() == len(rows)
    pending = apply_cash_to_receipt(both.pk, bill.pk, 30)['pending_id']    # receivables to payables
    again = _close(0)
    assert len(_rows(again)) == 2 and _kept(again) == (40.0, 0.0) == (_ledger('AR'), _ledger('AP'))
    assert (_gl_through(ar, again['dt_through']), _gl_through(ap, again['dt_through'])) == (40.0, 0.0)

    assert _rows(closed) == rows and (_gl_through(ar, end), _gl_through(ap, end)) == (70.0, -30.0)
    assert Document.objects.get(pk=closed['document_id']).config == record
    assert OrgBase.objects.get(pk=customer.pk).financial != live           # live aging follows today

    this = _rows(again)
    unapply_cash_application(pending, 'wrong bill')                        # closed through today: tomorrow
    assert _rows(again) == this and _rows(closed) == rows
    assert GlJournal.objects.filter(dt_document=again['dt_through'] + 1).count() == 2
    after = again['dt_through'] + 1
    assert (_ledger('AR'), _ledger('AP')) == (70.0, 30.0) == (_gl_through(ar, after), -_gl_through(ap, after))


def test_every_entry_of_a_closed_period_goes_to_the_next(customer, ar):
    """First posted late, unjournalized, posted again: the dates, and one note an entry on the record."""
    posted, late = _dated(_invoice(customer, 20.0)), _dated(_invoice(customer, 35.0))
    journalize_invoice(posted.pk)
    closed = _close(15)
    rows, after = _rows(closed), closed['dt_through'] + 1
    run_command(Actor.system(), 'journalize', 'invoice', late.pk, {})
    run_command(Actor.system(), 'unjournalize', 'invoice', posted.pk, {'reason': 'wrong price'})
    run_command(Actor.system(), 'journalize', 'invoice', posted.pk, {})
    assert _rows(closed) == rows
    assert set(GlJournal.objects.exclude(pk__in=[r['pk'] for r in rows]).values_list('dt_document', flat=True)) == {after}
    assert _gl_through(ar, after) == 55.0 and _gl_through(ar, after - 1) == 20.0
    assert len(_noted(late)) == 1 and len(_noted(posted)) == 2
    assert (f'dated {period_close.day_name(_ago(14))}, the first day of the next period: '
            f'{period_close.day_name(_ago(20))}, where it belongs, is in a closed period') in _noted(late)[0]
    assert [e['source'] for e in posted.comments['process']][-4:] == [
        'period-close', 'unjournalize', 'period-close', 'journalize']
    run_command(Actor.system(), 'unjournalize', 'invoice', posted.pk, {'reason': 'again'})
    assert len(_noted(posted)) == 2                                        # it reverses rows of the open period
    run_command(Actor.system(), 'journalize', 'invoice', posted.pk, {})
    assert len(_noted(posted)) == 3


def test_an_entry_with_no_document_moves_too():
    item = Item.objects.create(ida='counted', name='Counted')
    closed = _close(0)
    assert journalize_adjustment(item.pk, Decimal('-1'), Decimal('5'))['created'] == 2
    assert set(GlJournal.objects.values_list('dt_document', flat=True)) == {closed['dt_through'] + 1}
    assert len(_noted(item)) == 1


def test_the_warnings_come_first_and_the_record_keeps_the_lists(customer, vendor):
    client = make_authenticated_client()
    end = _ago(15).isoformat()
    paid = _dated(Cash.objects.create(customer_id=customer.pk, amount=Decimal('20.00'), method='check'))
    back = _dated(_refund(customer, '-5.00'))
    nobody = _dated(Cash.objects.create(type='cash-in', amount=Decimal('7.00'), method='cash'))
    sent = _dated(Cash.objects.create(type='cash-out', vendor_id=vendor.pk, amount=Decimal('40.00'), method='check', category='prepayment'))
    other = _dated(Cash.objects.create(type='cash-out', vendor_id=vendor.pk, amount=Decimal('9.00'), method='check', category='Travel'))
    Cash.objects.create(customer_id=customer.pk, amount=Decimal('99.00'), method='check')       # made after it

    shown = _post(client, 'get_period_status', end_date=end).json()['data']
    assert shown['closed_through'] is None and shown['may_close'] is True and shown['closes'] == []
    assert 'receivables 3 (22.00), payables 1 (-40.00)' in shown['warnings'][0] and 'not journalized yet: 5.' in shown['warnings'][1]
    asked = _post(client, 'close_period', end_date=end)
    assert asked.status_code == 409 and asked.json()['error']['code'] == 'confirm_close'
    details = asked.json()['error']['details']
    listed = details['unapplied_cash']
    assert listed == shown['unapplied_cash'] and closed_through() == 0
    assert {d['id'] for d in details['not_journalized']['documents']} == {paid.pk, back.pk, nobody.pk, sent.pk, other.pk}
    assert _post(client, 'close_period', end_date=end, proceed='no').status_code == 409

    owed, owing = listed['receivables'], listed['payables']
    assert (owed['count'], owed['total'], owing['count'], owing['total']) == (3, 22.0, 1, -40.0)
    assert [(p['model'], p['id'], p['total'], [c['id'] for c in p['cash']]) for p in owed['parties']] == [
        ('customer', customer.pk, 15.0, [paid.pk, back.pk]), ('', None, 7.0, [nobody.pk])]
    assert [(p['name'], [(c['id'], c['available']) for c in p['cash']]) for p in owing['parties']] == [
        ('Supplier', [(sent.pk, -40.0)])]

    done = _post(client, 'close_period', end_date=end, proceed=True)
    assert done.status_code == 200 and done.json()['data']['unapplied_cash'] == listed
    apply_cash_to_receipt(sent.pk, _bill(vendor).pk, 30)
    kept = Document.objects.get(pk=done.json()['data']['document_id'])
    assert kept.config['unapplied_cash'] == listed and kept.config['closed_by'] == 'testadmin@example.com'


def test_nothing_to_warn_of_asks_nothing(customer):
    _posted(_invoice(customer, 20.0), 20)
    assert _close(15, proceed=False)['warnings'] == []


def test_a_gl_out_of_balance_is_not_closed(customer, ar):
    invoice = _posted(_invoice(customer, 20.0), 20)
    GlJournal.objects.filter(source_id=invoice.pk, account=ar).update(debit=21)
    shown = get_period_status(_ago(15).isoformat())['gl']
    assert (shown['balanced'], shown['difference']) == (False, 1.0)
    assert [(e['source_model'], e['source_id'], e['difference']) for e in shown['out_of_balance']] == [('invoice', invoice.pk, 1.0)]
    with pytest.raises(Refused, match='debits 21.00, credits 20.00, difference 1.00') as refused:
        _close(15)
    assert refused.value.code == 'gl_out_of_balance' and closed_through() == 0


def test_only_those_who_journalize_may_close(django_user_model, customer):
    sales = django_user_model.objects.create(email='sales@example.com', role='sales', is_staff=True, is_active=True)
    client = make_authenticated_client(sales)
    assert _post(client, 'close_period', end_date=_ago(1).isoformat()).status_code == 403
    assert _post(client, 'reopen_period', reason='x').status_code == 403
    seen = _post(client, 'get_period_status')
    assert seen.status_code == 200 and seen.json()['data']['may_close'] is False


@pytest.mark.parametrize('step', ['aging_at', 'gl_balance', 'period_summary', 'record', 'mark'])
def test_a_close_that_half_fails_closes_nothing(customer, step, monkeypatch):
    invoice = _posted(_invoice(customer, 20.0), 20)

    def broken(*a, **k):
        raise RuntimeError('the disk is full')
    if step == 'record':
        monkeypatch.setattr(Document, 'save', broken)
    elif step == 'mark':
        real = period_close._mark_documents
        monkeypatch.setattr(period_close, '_mark_documents', lambda *a: (real(*a), broken()))
    else:
        monkeypatch.setattr(period_close, step, broken)
    answer = _post(make_authenticated_client(), 'close_period', end_date=_ago(15).isoformat())
    assert answer.status_code == 500 and 'the disk is full' in answer.json()['message']
    invoice.refresh_from_db()
    assert 'period_close' not in invoice.metadata and closed_through() == 0


def test_the_mark_follows_the_gl_period(customer):
    """A document of a closed period posted after it is in the next period's GL, so that close marks it."""
    _posted(_invoice(customer, 20.0), 20)
    late = _dated(_invoice(customer, 35.0))
    assert _close(15)['documents_marked'] == 1
    journalize_invoice(late.pk)
    assert _close(10)['documents_marked'] == 1
    late.refresh_from_db()
    assert late.metadata['period_close']['end_date'] == _ago(10).isoformat()


# ── refunds ──────────────────────────────────────────────────────────────────

MIGRATION = importlib.import_module('apps.transactions.migrations.0071_refund_expense')
REFUNDS = '6570-refunds_nothing_returned'


def test_a_refund_paid_as_an_expense(customer, ar, bank):
    """Bill, 2026-12-20: "It own account supports better awareness of count and amount of refunds." The
    customer's balance and the inventory do not move, and it waits for nothing."""
    item = Item.objects.create(ida='sold', name='Sold')
    before = (Item.objects.filter(pk=item.pk).values().get(), _owed(customer))
    cash = _dated(_refund(customer, category='refund-expense'))
    journalize_cash(cash.pk)
    assert _gl(cash) == {REFUNDS: 50.0, bank: -50.0}
    assert (Item.objects.filter(pk=item.pk).values().get(), _owed(customer)) == before and _owed(customer) == 0
    assert unapplied_cash(cash.dt_created)['receivables']['count'] == unapplied_cash(cash.dt_created)['payables']['count'] == 0

    for amount in ('-30.00', '-5.00'):                                     # the receivables method is listed
        other = _dated(_refund(customer, amount, category='refund'))
        journalize_cash(other.pk)
    assert _gl(other)[ar] == 5.0 and unapplied_cash(cash.dt_created)['receivables']['total'] == -35.0
    assert _close(15)['summary']['refunds'] == {'credit_memo': {'count': 2, 'amount': -35.0},
                                                'expense': {'count': 1, 'amount': -50.0}}


def _cash_list(new=None):
    setting = Setting.objects.get(purpose='wc:model', parent_model='cash')
    if new is not None:
        Setting.objects.filter(pk=setting.pk).update(config={**setting.config, 'selectlists': {'category': new}})
    return (new if new is not None else setting.config['selectlists']['category'])


def test_0071_adds_the_account_and_the_category_and_changes_nothing_edited(customer):
    shipped = _cash_list()
    assert [o for o in shipped if o['expense']] == [
        {'label': 'Refund, nothing returned', 'value': 'refund-expense', 'expense': True, 'gl_account': REFUNDS}]
    old = [{'label': 'Deposit', 'value': 'deposit', 'expense': False}, {'label': 'Refund', 'value': 'refund', 'expense': False}]
    _cash_list(old)
    GlAccount.objects.filter(ida=REFUNDS).delete()
    GlAccount.objects.create(ida='6570-storage', name='Storage', type='expense')
    MIGRATION.forward(dj_apps, None)
    made = GlAccount.objects.get(ida='6571-refunds_nothing_returned')
    assert (made.type, made.category) == ('expense', 'operating-expenses') and 'nothing comes back' in str(made.comments)
    assert _cash_list() == [old[0], {'label': 'Refund against a credit memo', 'value': 'refund', 'expense': False},
                            {'label': 'Refund, nothing returned', 'value': 'refund-expense', 'expense': True, 'gl_account': made.ida}]
    MIGRATION.back(dj_apps, None)
    assert _cash_list() == old
    edited = [{'label': 'Money back', 'value': 'refund', 'expense': False}, {'label': 'Ours', 'value': 'refund-expense', 'gl_account': '6950-general_admin'}]
    _cash_list(edited)
    count = GlAccount.objects.count()
    MIGRATION.forward(dj_apps, None)
    assert _cash_list() == edited and GlAccount.objects.count() == count


# ── closes kept before ───────────────────────────────────────────────────────

def test_0024_reads_the_closes_kept_by_month(customer):
    migration = importlib.import_module('apps.accounts.migrations.0024_books_close_through_a_date')
    company = Setting.objects.get(purpose='wc:company_profile')
    accounting = {k: v for k, v in company.config['accounting'].items() if k != 'period'}
    Setting.objects.filter(pk=company.pk).update(config={**company.config, 'accounting': accounting})
    made = [Document.objects.create(name=f'EOM {n}', target_model='eom_close', config={'period': period, **more})
            for n, (period, more) in enumerate([('2026-10', {}), ('2026-10', {}), ('2026-11', {'reopened': True})])]
    invoice = _invoice(customer, 20.0)
    Invoice.objects.filter(pk=invoice.pk).update(metadata={**invoice.metadata, 'eom': {'period_locked': '2026-10', 'dt_period_locked': 5}})
    migration.forward(dj_apps, None)
    assert [Document.objects.get(pk=d.pk).status for d in made] == ['superseded', 'active', 'reopened']
    assert last_close().pk == made[1].pk and last_close().config['end_date'] == '2026-10-31'
    assert closed_through() == int(datetime(2026, 11, 1, tzinfo=ZoneInfo('UTC')).timestamp() * 1000) - 1
    invoice.refresh_from_db()
    assert invoice.metadata['period_close'] == {'end_date': '2026-10-31', 'dt_marked': 5} and 'eom' not in invoice.metadata
    assert Setting.objects.get(pk=company.pk).config['accounting'] == {**accounting, 'period': {'length': 'month', 'week_ends': 'sunday'}}
    assert len(get_period_status(_ago(1).isoformat())['closes']) == 3


def test_the_commission_kept_is_what_the_periods_gl_holds():
    """L2c-025: it summed the commission written on the period's invoices, posted or not."""
    expense, payable, dt = role_account('commission_expense'), role_account('commission_payable'), day_span(_ago(10))[0]

    def entry(amount, model='invoice_commission', debit=expense, credit=payable, dt=dt):
        for side, account in (('debit', debit), ('credit', credit)):
            GlJournal.objects.create(ida='CM-1', account=account, source_model=model, source_id=1, dt_document=dt,
                                     **{side: amount})
    Invoice.objects.filter(pk=_dated(_invoice(_customer_org(), 50.0), 10).pk).update(commission={'total': 99, 'reps': []})
    entry(40)
    entry(40, 'invoice_commission_reversal', payable, expense)
    entry(30)
    entry(7, dt=day_span(_ago(1))[0])                       # after the period
    summary = period_close.period_summary(period_close._period(_ago(5).isoformat()))
    assert summary['total_commissions'] == 30.0


def _customer_org():
    return OrgBase.objects.create(company='Buyer', org_type='customer', is_active=True)
