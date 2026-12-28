"""Cash paid to a vendor before the bill, marked as a prepayment (Bill, 2026-12-20, Q417).

Marked (category prepayment) it debits accounts payable and is the vendor's credit until a receipt
uses it; the receipt brings the cost, so the cost is counted once. Unmarked it is an expense. Its
journal entry, its preview (metadata.gl_accounts) and its ledger row say the same thing.
"""
from decimal import Decimal

import pytest
from django.db.models import Sum

from apps.accounts.models import GlJournal, Ledger
from apps.accounts.services import ledger_balance
from apps.accounts.services.chart import role_account
from apps.accounts.services.journalize import journalize_cash
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.core.services.verbs import run_command
from apps.orgs.models import Customer, OrgBase, Vendor
from apps.transactions.models import Cash, Receipt, ReceiptLine
from tests.helpers.cash import flow

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]


@pytest.fixture
def vendor():
    return Vendor.objects.create(company='Prepaid Vendor')


def _cash(vendor=None, amount='-100.00', category='prepayment', **fields):
    return Cash.objects.create(vendor_id=vendor and vendor.pk, **flow(amount), method='check',
                               status='complete', category=category, **fields)


def _receipt(vendor, total=60.0):
    receipt = Receipt.objects.create(vendor_id=vendor.pk, terms='N30')
    ReceiptLine.objects.create(receipt=receipt, item={'description': 'Freight'}, quantity={'active': 1},
                               cost={'unit': total})
    receipt.refresh_from_db()
    return receipt


def _rows(doc):
    return [(r.source, r.org_id, float(r.value_original), float(r.value_available)) for r in
            Ledger.objects.filter(model_name=doc._meta.model_name, parent_id=doc.pk).order_by('pk')]


def _preview(cash):
    cash.refresh_from_db()
    return {p['side']: (p['account'], p['amount']) for p in cash.metadata['gl_accounts']['postings']}


def _posted(cash):
    return {('debit' if r.debit else 'credit'): (r.account, float(r.debit or r.credit))
            for r in GlJournal.objects.filter(source_model='cash', source_id=cash.pk)}


def _net(account):
    t = GlJournal.objects.filter(account=account).aggregate(d=Sum('debit'), c=Sum('credit'))
    return Decimal(str(t['d'] or 0)) - Decimal(str(t['c'] or 0))


def _summary(vendor):
    return OrgBase.objects.get(pk=vendor.pk).financial['summary']


def _use(cash, receipt, amount):
    return run_command(Actor.system(), 'apply_balance', 'receipt', receipt.pk,
                       {'cash_id': cash.pk, 'amount': amount})


def test_a_prepayment_is_the_vendors_credit_in_every_place(vendor):
    cash = _cash(vendor)
    payable, bank = role_account('accounts_payable'), role_account('undeposited_funds')
    assert _rows(cash) == [('AP', vendor.pk, -100.0, -100.0)]
    assert _preview(cash) == {'debit': (payable, 100.0), 'credit': (bank, 100.0)}
    journalize_cash(cash.pk)
    assert _posted(cash) == _preview(cash)
    summary = _summary(vendor)
    assert (summary['unapplied_payments'], summary['net'], summary['in_step']) == (100.0, -100.0, True)
    from apps.accounts.services.aged_payables import aged_payables_report
    owed, = aged_payables_report(vendor_ids=[vendor.pk])['vendors']
    assert owed['balance_due'] == -100.0
    assert [(line['type'], line['balance']) for line in owed['lines']] == [('Prepayment', -100.0)]


def test_unmarked_cash_is_an_expense_in_every_place(vendor):
    cash = _cash(vendor, category='')
    expense, bank = role_account('default_expense'), role_account('undeposited_funds')
    assert _rows(cash) == []
    assert _preview(cash) == {'debit': (expense, 100.0), 'credit': (bank, 100.0)}
    journalize_cash(cash.pk)
    assert _posted(cash) == _preview(cash)
    summary = _summary(vendor)
    assert (summary['unapplied_payments'], summary['net'], summary['in_step']) == (0.0, 0.0, True)


@pytest.mark.parametrize('posted_first', [True, False])
def test_the_receipt_that_uses_it_brings_the_cost_once(vendor, posted_first):
    cash = _cash(vendor)
    if posted_first:
        journalize_cash(cash.pk)
    receipt = _receipt(vendor)
    _use(cash, receipt, 60)
    if not posted_first:
        journalize_cash(cash.pk)
    receipt.refresh_from_db()
    assert receipt.totals['balance'] == 0
    assert _rows(receipt) == [('AP', vendor.pk, 60.0, 0.0)]
    assert _rows(cash) == [('AP', vendor.pk, -100.0, -40.0)]
    summary = _summary(vendor)
    assert (summary['payable'], summary['unapplied_payments'], summary['in_step']) == (0.0, 40.0, True)
    # The payment debited accounts payable and no expense, so the bill's own entry is the one cost.
    assert _net(role_account('accounts_payable')) == Decimal('100')
    assert _net(role_account('default_expense')) == 0
    assert _posted(cash) == _preview(cash)


def test_the_bill_and_its_prepayment_leave_one_cost_in_the_journal(vendor):
    """Bought for 60, prepaid 100: 60 of cost, 100 out of the bank, 40 the vendor still owes us."""
    from apps.accounts.services.journalize import journalize_receipt
    cash = _cash(vendor)
    journalize_cash(cash.pk)
    receipt = _receipt(vendor)
    _use(cash, receipt, 60)
    out = journalize_receipt(receipt.pk)
    assert out.get('created'), out
    payable, bank = role_account('accounts_payable'), role_account('undeposited_funds')
    assert _net(payable) == Decimal('40') and _net(bank) == Decimal('-100')
    cost = sum(_net(a) for a in set(GlJournal.objects.values_list('account', flat=True)) - {payable, bank})
    assert cost == Decimal('60')


def test_one_prepayment_pays_two_bills(vendor):
    cash = _cash(vendor)
    for total in (60, 40):
        _use(cash, _receipt(vendor, total), total)
    assert _rows(cash) == [('AP', vendor.pk, -100.0, 0.0)]
    assert journalize_cash(cash.pk)['created'] == 2
    assert _posted(cash) == _preview(cash)
    assert _posted(cash)['debit'] == (role_account('accounts_payable'), 100.0)


def test_marking_and_unmarking_move_every_place(vendor):
    cash = _cash(vendor, category='')
    for category, row, role in (('prepayment', [('AP', vendor.pk, -100.0, -100.0)], 'accounts_payable'),
                                ('', [], 'default_expense')):
        save_record(Actor.system(), {'model_name': 'cash', 'id': cash.pk, 'category': category or {'mode': 'delete'}})
        assert (_rows(cash), _preview(cash)['debit'][0]) == (row, role_account(role))
        assert _summary(vendor)['unapplied_payments'] == (100.0 if category else 0.0)


def test_saved_again_nothing_changes(vendor):
    cash = _cash(vendor)
    for _ in range(2):
        Cash.objects.get(pk=cash.pk).save()
        assert _rows(cash) == [('AP', vendor.pk, -100.0, -100.0)]
    assert _summary(vendor)['unapplied_payments'] == 100.0


def test_another_vendor_takes_the_credit_with_the_cash(vendor):
    other = Vendor.objects.create(company='Other Vendor')
    cash = _cash(vendor)
    cash.vendor = other
    cash.save()
    assert _rows(cash) == [('AP', other.pk, -100.0, -100.0)]
    assert (_summary(vendor)['unapplied_payments'], _summary(other)['unapplied_payments']) == (0.0, 100.0)


def test_deleted_it_leaves_no_credit(vendor):
    cash = _cash(vendor)
    pk = cash.pk
    cash.delete()
    assert not Ledger.objects.filter(model_name='cash', parent_id=pk).exists()
    assert _summary(vendor)['unapplied_payments'] == 0.0


def test_rebuilding_the_vendors_ledgers_gives_the_same_rows(vendor):
    cash, receipt = _cash(vendor), _receipt(vendor)
    _use(cash, receipt, 25)
    before = _rows(cash), _rows(receipt)
    ledger_balance.rebuild_org_ledgers(OrgBase.objects.get(pk=vendor.pk))
    assert (_rows(cash), _rows(receipt)) == before == (
        [('AP', vendor.pk, -100.0, -75.0)], [('AP', vendor.pk, 60.0, 35.0)])


def test_a_prepayment_names_a_vendor_and_is_money_out(vendor):
    for bad, word in (({'vendor': None}, 'Name the vendor'), ({'vendor': vendor, 'amount': '100.00'}, 'cash-out')):
        with pytest.raises(Refused) as e:
            _cash(**bad)
        assert e.value.code == 'prepayment_needs_vendor' and word in str(e.value)


def test_a_posted_prepayment_is_not_unmarked(vendor):
    cash = _cash(vendor)
    journalize_cash(cash.pk)
    with pytest.raises(Refused):
        save_record(Actor.system(), {'model_name': 'cash', 'id': cash.pk, 'category': 'refund'})


def test_a_receipt_names_the_payment_and_takes_no_more_than_it_owes(vendor):
    cash, receipt = _cash(vendor), _receipt(vendor)
    for data, code in (({}, 'cash_id_required'), ({'cash_id': cash.pk, 'amount': 61}, 'amount_exceeds_balance')):
        with pytest.raises(Refused) as e:
            run_command(Actor.system(), 'apply_balance', 'receipt', receipt.pk, data)
        assert e.value.code == code
    other = _receipt(Vendor.objects.create(company='Other Vendor'))
    with pytest.raises(Refused) as e:
        _use(cash, other, 10)
    assert e.value.code == 'apply_refused'


def test_a_refund_to_a_customer_is_still_the_customers():
    customer = Customer.objects.create(company='Refunded Co')
    cash = Cash.objects.create(type='cash-out', customer_id=customer.pk, amount=Decimal('20.00'), method='check', status='complete')
    assert _rows(cash) == [('AR', customer.pk, 20.0, 20.0)]


def test_cash_with_no_money_previews_no_entry():
    assert 'gl_accounts' not in (Cash.objects.create(amount=0).metadata or {})


def test_the_migration_offers_the_word_once():
    from importlib import import_module

    from django.apps import apps
    from apps.core.models import Setting
    migration = import_module('apps.transactions.migrations.0069_cash_prepayment_category')
    Setting.objects.filter(purpose='wc:model', parent_model='cash').delete()
    s = Setting(purpose='wc:model', parent_model='cash', name='cash', config={'selectlists': {'category': [
        {'label': 'Deposit', 'value': 'deposit'}, {'label': 'Refund', 'value': 'refund'}]}})
    s._setting_create_authorized = True
    s.save()
    for _ in range(2):
        migration.forward(apps, None)
        s.refresh_from_db()
        assert [o['value'] for o in s.config['selectlists']['category']] == ['deposit', 'prepayment', 'refund']
    migration.back(apps, None)
    s.refresh_from_db()
    assert [o['value'] for o in s.config['selectlists']['category']] == ['deposit', 'refund']
