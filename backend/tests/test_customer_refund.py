"""A refund to a customer (Bill, 2026-12-20): "I have always paid them as a credit memo (negative invoice)
cleared by a negative cash." The credit memo credits receivables, the cash debits them, and no expense is
touched, in whatever order they are entered. What the GL holds in receivables is what the Statement says."""
import json
from decimal import Decimal
from pathlib import Path

import pytest
from django.db.models import Sum

from apps.accounts.models import GlJournal, Ledger
from apps.accounts.services.aged_receivables import customer_statement
from apps.accounts.services.chart import role_account
from apps.accounts.services.journalize import journalize_cash, journalize_invoice
from apps.ai_assistant.models.alice import AliceObservation
from apps.core.models import Pending, Setting
from apps.core.services.door import Actor, Refused
from apps.core.services.verbs import run_command
from apps.orgs.models import Customer, OrgBase, Vendor
from apps.transactions.models import Cash, Invoice, InvoiceLine, Receipt, ReceiptLine
from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice, unapply_cash_application
from apps.transactions.services.cash.cash_pending_receipt import apply_cash_to_receipt
from tests.helpers.auth import make_authenticated_client
from tests.helpers.cash import flow

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]


@pytest.fixture(autouse=True)
def receivables():
    from apps.accounts.services.finance_charges import receivables_config
    bundle = json.loads((Path(__file__).resolve().parents[1] / 'settings-bundle.json').read_text())
    shipped = next(s['config']['receivables'] for s in bundle['settings']
                   if 'receivables' in (s.get('config') or {}))
    company = Setting.objects.get(purpose='wc:company_profile')
    Setting.objects.filter(pk=company.pk).update(config={**company.config, 'receivables': shipped})
    assert receivables_config()


@pytest.fixture(autouse=True)
def categories():
    """The cash category list as shipped."""
    bundle = json.loads((Path(__file__).resolve().parents[1] / 'settings-bundle.json').read_text())
    shipped = next(s['config']['selectlists'] for s in bundle['settings']
                   if s.get('purpose') == 'wc:model' and s.get('parent_model') == 'cash')
    setting, _ = Setting.objects.get_or_create(purpose='wc:model', parent_model='cash', defaults={'ida': 'wc-model-cash'})
    Setting.objects.filter(pk=setting.pk).update(config={**(setting.config or {}), 'selectlists': shipped})


@pytest.fixture
def customer():
    return Customer.objects.create(company='Refunded Customer')


@pytest.fixture
def ar():
    return role_account('accounts_receivable')


@pytest.fixture
def bank():
    return role_account('undeposited_funds')


def _invoice(customer, total=-50.0):
    invoice = Invoice.objects.create(customer_id=customer.pk, terms='N30', status='released')
    InvoiceLine.objects.create(invoice=invoice, item={'description': 'Returned'},
                               quantity={'active': 1 if total > 0 else -1}, price={'unit': abs(total)})
    invoice.refresh_from_db()
    assert invoice.totals['total'] == total
    return invoice


def _refund(customer, amount='-50.00', **fields):
    return Cash.objects.create(customer_id=customer and customer.pk, **flow(amount), method='check',
                               status='complete', **fields)


def _gl(*docs):
    """{account: net debit}, reversals included; the whole GL balances."""
    whole = GlJournal.objects.aggregate(d=Sum('debit'), c=Sum('credit'))
    assert round(whole['d'] or 0, 2) == round(whole['c'] or 0, 2)
    net = {}
    for doc in docs:
        name = doc._meta.model_name
        for row in GlJournal.objects.filter(source_model__in=[name, f'{name}_reversal'], source_id=doc.pk):
            net[row.account] = round(net.get(row.account, 0) + (row.debit or 0) - (row.credit or 0), 2)
    return {account: amount for account, amount in net.items() if amount}


def _owed(customer):
    """What they owe, the same in every place that says it."""
    summary = OrgBase.objects.get(pk=customer.pk).financial['summary']
    assert summary['in_step'], summary['mismatches']
    ledger = round(sum(float(r.value_available) for r in Ledger.objects.filter(org_id=customer.pk, source='AR')), 2)
    assert summary['net'] == ledger == customer_statement(customer.pk)['statement']['balance_due']
    return ledger


def _open(doc):
    doc.refresh_from_db()
    return doc.totals['balance'] if hasattr(doc, 'totals') else float(doc.available)


@pytest.mark.parametrize('order', ['memo first', 'cash first', 'applied before either posts'])
def test_the_credit_memo_and_the_cash_clear_each_other(customer, ar, bank, order):
    if order == 'cash first':
        cash = _refund(customer)
        journalize_cash(cash.pk)
        assert _gl(cash) == {ar: 50.0, bank: -50.0} and _owed(customer) == 50.0    # it waits for its memo
        memo = _invoice(customer)
        journalize_invoice(memo.pk)
    else:
        memo = _invoice(customer)
        if order == 'memo first':
            journalize_invoice(memo.pk)
            assert _gl(memo)[ar] == -50.0 and _owed(customer) == -50.0
        cash = _refund(customer)
    assert apply_cash_to_invoice(cash.pk, memo.pk, -50)['applied']
    journalize_cash(cash.pk), journalize_invoice(memo.pk)
    assert (_open(memo), _open(cash), _owed(customer)) == (0, 0, 0)
    net = _gl(cash, memo)
    assert ar not in net and _gl(cash) == {ar: 50.0, bank: -50.0}
    assert GlJournal.objects.filter(source_model='cash').count() == 2              # nothing moved: it was there

    unapply_cash_application(Pending.objects.get(changes__cash_id=cash.pk).pk, 'wrong memo')
    assert (_open(memo), _open(cash), _owed(customer)) == (-50.0, 50.0, 0)
    assert ar not in _gl(cash, memo)


def test_part_refunded(customer, ar):
    memo, cash = _invoice(customer), _refund(customer, '-30.00')
    journalize_invoice(memo.pk), journalize_cash(cash.pk)
    apply_cash_to_invoice(cash.pk, memo.pk, -30)
    assert (_open(memo), _open(cash), _owed(customer), _gl(memo, cash)[ar]) == (-20.0, 0, -20.0, -20.0)


def test_from_the_invoice_screen(customer, ar):
    """apply_balance names the cash, or takes the oldest; add_cash makes it. Every amount is negative."""
    client = make_authenticated_client()
    named, oldest, added = _invoice(customer), _invoice(customer), _invoice(customer)
    first = _refund(customer)
    url = '/wcapi/invoice/{}/{}/'.format
    assert client.post(url(named.pk, 'apply_balance'), {'cash_id': first.pk, 'amount': -50}, format='json').status_code == 200
    _refund(customer, '-30.00'), _refund(customer, '-30.00')
    assert client.post(url(oldest.pk, 'apply_balance'), {}, format='json').status_code == 200
    assert client.post(url(added.pk, 'add_cash'), {'amount': -50, 'method': 'check'}, format='json').status_code == 200
    assert [_open(i) for i in (named, oldest, added)] == [0, 0, 0] and _owed(customer) == 10.0
    for cash in Cash.objects.all():
        journalize_cash(cash.pk)
    assert sum(_gl(c)[ar] for c in Cash.objects.all()) == 160.0


def test_more_than_the_memo_is_refused_and_an_invoice_takes_no_refund(customer):
    memo, cash = _invoice(customer), _refund(customer, '-80.00')
    for amount in (-80, 50):
        with pytest.raises(Refused):
            run_command(Actor.system(), 'apply_balance', 'invoice', memo.pk, {'cash_id': cash.pk, 'amount': amount})
    with pytest.raises(Refused):
        run_command(Actor.system(), 'apply_balance', 'invoice', _invoice(customer, 50.0).pk, {'cash_id': cash.pk, 'amount': -50})
    assert _open(cash) == 80.0


def test_an_expense_category_stays_an_expense_until_it_is_applied(customer, ar, bank):
    """The ledger follows the GL: it is on nobody's account. What is applied moves to receivables."""
    cash = _refund(customer, category='Travel')
    journalize_cash(cash.pk)
    expense = next(a for a, n in _gl(cash).items() if n > 0)
    assert expense not in (ar, bank) and _owed(customer) == 0
    assert not Ledger.objects.filter(model_name='cash', parent_id=cash.pk).exists()
    memo = _invoice(customer)
    journalize_invoice(memo.pk)
    pending = apply_cash_to_invoice(cash.pk, memo.pk, -30)['pending_id']
    assert _gl(cash) == {expense: 20.0, ar: 30.0, bank: -50.0}
    assert (_open(memo), _owed(customer), _gl(cash, memo)[ar]) == (-20.0, -20.0, -20.0)
    said = AliceObservation.objects.get(dedup_key=f'cash-out-to-receivable:{pending}')
    assert f'credit memo {memo.ida}' in said.message and said.config['amount'] == 30.0
    for record in (cash, memo):
        record.refresh_from_db()
        assert any(e.get('key') == said.dedup_key for e in record.comments['process'])
    unapply_cash_application(pending, 'wrong memo')
    assert _gl(cash) == {expense: 50.0, bank: -50.0} and _owed(customer) == -50.0


def test_an_expense_applied_before_it_posts_moves_when_it_posts_and_each_time(customer, ar, bank):
    memo, cash = _invoice(customer), _refund(customer, category='Travel')
    apply_cash_to_invoice(cash.pk, memo.pk, -50)
    for _ in range(2):
        journalize_cash(cash.pk)
        assert _gl(cash) == {ar: 50.0, bank: -50.0}
        run_command(Actor.system(), 'unjournalize', 'cash', cash.pk, {'reason': 'again'})
        assert _gl(cash) == {}


@pytest.mark.parametrize('category', ['refund', 'credit-memo', 'standard'])
def test_a_category_that_is_no_expense_is_a_refund(customer, ar, category):
    cash = _refund(customer, category=category)
    journalize_cash(cash.pk)
    assert _gl(cash)[ar] == 50.0 and _owed(customer) == 50.0


def test_cash_that_names_nobody_is_an_expense_and_moves_to_the_memo_it_clears(customer, ar, bank):
    cash, memo = _refund(None), _invoice(customer)
    journalize_cash(cash.pk)
    assert ar not in _gl(cash)
    apply_cash_to_invoice(cash.pk, memo.pk, -50)
    assert _gl(cash) == {ar: 50.0, bank: -50.0} and _owed(customer) == 0


def test_the_customers_own_receivables_account(customer, bank):
    OrgBase.objects.filter(pk=customer.pk).update(gl_accounts={'ar': '1110-other_receivables'})
    memo, cash = _invoice(customer), _refund(customer)
    journalize_invoice(memo.pk), journalize_cash(cash.pk)
    assert _gl(cash) == {'1110-other_receivables': 50.0, bank: -50.0}
    assert '1110-other_receivables' not in _gl(cash, memo)


def test_posted_as_a_refund_then_used_on_a_vendors_bill(customer, ar, bank):
    """Cash that names a customer and a vendor: what the bill takes moves from receivables to payables."""
    vendor = Vendor.objects.create(company='Also A Vendor')
    cash = _refund(customer, vendor_id=vendor.pk)
    journalize_cash(cash.pk)
    receipt = Receipt.objects.create(vendor_id=vendor.pk, terms='N30')
    ReceiptLine.objects.create(receipt=receipt, item={'description': 'Parts'}, quantity={'active': 1}, cost={'unit': 30.0})
    pending = apply_cash_to_receipt(cash.pk, receipt.pk, 30)['pending_id']
    assert _gl(cash) == {ar: 20.0, role_account('accounts_payable'): 30.0, bank: -50.0} and _owed(customer) == 20.0
    unapply_cash_application(pending, 'wrong bill')
    assert _gl(cash) == {ar: 50.0, bank: -50.0} and _owed(customer) == 50.0


def test_what_is_left_of_a_credit_memo_is_written_off_without_money(customer, ar, bank):
    memo = _invoice(customer, -2.0)
    journalize_invoice(memo.pk)
    cash = _refund(customer, '-2.00')
    Cash.objects.filter(pk=cash.pk).update(method='write-off')
    journalize_cash(cash.pk)
    assert _gl(cash) == {ar: 2.0, role_account('bad_debt_writeoff'): -2.0}


def test_money_back_on_an_invoice_reopens_it(customer, ar):
    invoice = _invoice(customer, 100.0)
    journalize_invoice(invoice.pk)
    paid = _refund(customer, '100.00')
    apply_cash_to_invoice(paid.pk, invoice.pk, 100)
    back = _refund(customer, '-30.00')
    apply_cash_to_invoice(back.pk, invoice.pk, -30)
    journalize_cash(paid.pk), journalize_cash(back.pk)
    assert (_open(invoice), _open(back), _owed(customer), _gl(invoice, paid, back)[ar]) == (30.0, 0, 30.0, 30.0)


def test_the_category_list_says_what_is_no_expense(customer, ar):
    """The mark is on the list in its Setting (transactions 0070); the company can put it on its own.
    Only a refund with nothing returned ships as an expense (0071)."""
    setting = Setting.objects.get(purpose='wc:model', parent_model='cash')
    before = setting.config
    marked = {e['value']: e.get('expense') for e in before['selectlists']['category']}
    assert marked.pop('refund-expense') is True and marked and set(marked.values()) == {False}
    own = [*before['selectlists']['category'], {'label': 'Travel', 'value': 'Travel'},
           {'label': 'Goodwill', 'value': 'Goodwill', 'expense': False}]
    Setting.objects.filter(pk=setting.pk).update(config={**before, 'selectlists': {**before['selectlists'], 'category': own}})
    travel, goodwill = _refund(customer, category='Travel'), _refund(customer, category='Goodwill')
    journalize_cash(travel.pk), journalize_cash(goodwill.pk)
    assert ar not in _gl(travel) and _gl(goodwill)[ar] == 50.0 and _owed(customer) == 50.0


SIX = [{'label': label, 'value': value, 'expense': False} for label, value in (
    ('Standard', 'standard'), ('Deposit', 'deposit'), ('Prepayment', 'prepayment'), ('Refund', 'refund'),
    ('Credit Memo', 'credit-memo'), ('Write-off', 'write-off'))]


def _migrated(category):
    """The category list after 0069 and 0070, as an installed copy holds it before them."""
    import importlib
    from django.apps import apps
    setting = Setting.objects.get(purpose='wc:model', parent_model='cash')
    lists = {} if category is None else {'category': category}
    Setting.objects.filter(pk=setting.pk).update(config={**setting.config, 'selectlists': lists})
    for name in ('0069_cash_prepayment_category', '0070_cash_categories_that_are_no_expense'):
        importlib.import_module(f'apps.transactions.migrations.{name}').forward(apps, None)
    setting.refresh_from_db()
    return setting.config['selectlists']['category']


@pytest.mark.parametrize('before', [None, [], {}])
def test_0070_fills_an_empty_category_list(customer, ar, before):
    Cash.objects.create(type='cash-out', customer_id=customer.pk, amount=Decimal('5.00'), category='Travel')
    assert _migrated(before) == [*SIX, {'label': 'Travel', 'value': 'Travel'}]
    cash = _refund(customer, category='refund')
    journalize_cash(cash.pk)
    assert _gl(cash)[ar] == 50.0


def test_0070_turns_the_older_account_map_into_the_list(customer, ar, bank):
    assert _migrated({'gl_map': {'Travel': '6950-general_admin', 'refund': '4910-sales_returns', 'Meals': ''}}) == [
        *SIX[:3], {**SIX[3], 'gl_account': '4910-sales_returns'}, *SIX[4:],
        {'label': 'Meals', 'value': 'Meals'},           # jsonb keeps the shorter key first
        {'label': 'Travel', 'value': 'Travel', 'gl_account': '6950-general_admin'}]
    cash = _refund(customer, category='refund')
    journalize_cash(cash.pk)
    assert _gl(cash)[ar] == 50.0


def test_0070_marks_a_list_and_adds_a_word_its_cash_uses(customer):
    """A list that says already, or in plain words, is kept; what its cash uses and it lacks is added."""
    Cash.objects.create(type='cash-out', customer_id=customer.pk, amount=Decimal('5.00'), category='deposit')
    before = ['standard', {'label': 'Money back', 'value': 'refund'}, {'label': 'Travel', 'value': 'Travel'},
              {'label': 'Write-off', 'value': 'write-off', 'expense': True}, SIX[2]]
    after = [{'label': 'standard', 'value': 'standard', 'expense': False}, {'label': 'Money back', 'value': 'refund', 'expense': False},
             *before[2:], SIX[1]]
    assert _migrated(before) == after and _migrated(after) == after


@pytest.mark.parametrize('before', ['refund', {'refund': '4910'}, {'gl_map': ['refund']}, [{'label': 'Refund'}], [7]])
def test_0070_stops_on_a_shape_it_does_not_know(before):
    with pytest.raises(ValueError, match='cash category list in Setting .* Nothing was changed'):
        _migrated(before)


def test_0070_stops_when_cash_has_no_definition(customer):
    import importlib
    from django.apps import apps
    step = importlib.import_module('apps.transactions.migrations.0070_cash_categories_that_are_no_expense')
    Setting.objects.filter(purpose='wc:model', parent_model='cash').delete()
    step.forward(apps, None)                                          # a new installation has no cash yet
    _refund(customer, category='refund')
    with pytest.raises(ValueError, match='no model definition'):
        step.forward(apps, None)
