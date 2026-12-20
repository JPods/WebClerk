"""A vendor payment posted as an expense and then applied to a bill is accepted and balanced (Bill,
2026-12-20, Q422): the amount applied moves from the expense to accounts payable, and back when the
payment is taken off. Each record it touches carries a note, and Alice's log a line."""
from decimal import Decimal

import pytest
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.accounts.models import GlJournal, Ledger
from apps.accounts.services.chart import role_account
from apps.accounts.services.journalize import journalize_cash, journalize_receipt
from apps.ai_assistant.models.alice import AliceObservation
from apps.ai_assistant.services.watch_accounting import check_expense_for_a_bill
from apps.core.models import Pending
from apps.core.services.door import Actor, Refused
from apps.core.services.verbs import run_command
from apps.docs.models import Document
from apps.orgs.models import Vendor
from apps.transactions.models import Cash, Purchase, PurchaseLine, Receipt, ReceiptLine
from apps.transactions.services.cash.cash_door import CashDoorError, reverse_application
from apps.transactions.services.cash.cash_pending import unapply_cash_application
from apps.transactions.services.cash.cash_pending_receipt import apply_cash_to_receipt, apply_receipt_cash_pending
from tests.helpers.auth import make_authenticated_client

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]


@pytest.fixture
def vendor():
    return Vendor.objects.create(company='Checkbook Vendor')


def _expense(vendor, amount='-200.00', category=''):
    cash = Cash.objects.create(vendor_id=vendor.pk, amount=Decimal(amount), method='check', status='complete',
                               category=category)
    assert journalize_cash(cash.pk)['created'] == 2
    return cash


def _receipt(vendor, total=153.12, purchase=None):
    link = {'source_type': 'purchase-receipt', 'parent_model': 'purchase', 'parent_id': purchase.pk} if purchase else {}
    receipt = Receipt.objects.create(vendor_id=vendor.pk, terms='N30', **link)
    ReceiptLine.objects.create(receipt=receipt, item={'description': 'Parts'}, quantity={'active': 1},
                               cost={'unit': total})
    receipt.refresh_from_db()
    return receipt


def _purchase(vendor):
    purchase = Purchase.objects.create(vendor_id=vendor.pk, terms='N30', status='released')
    PurchaseLine.objects.create(purchase=purchase, item={'description': 'Parts'}, quantity={'active': 1},
                                cost={'unit': 153.12})
    return purchase


def _gl(*docs):
    """{account: net debit} of the documents' rows, reversals included. The whole GL balances."""
    whole = GlJournal.objects.aggregate(d=Sum('debit'), c=Sum('credit'))
    assert round(whole['d'] or 0, 2) == round(whole['c'] or 0, 2)
    net = {}
    for doc in docs:
        name = doc._meta.model_name
        for row in GlJournal.objects.filter(source_model__in=[name, f'{name}_reversal'], source_id=doc.pk):
            net[row.account] = round(net.get(row.account, 0) + (row.debit or 0) - (row.credit or 0), 2)
    return {account: amount for account, amount in net.items() if amount}


def _expense_account(cash):
    return GlJournal.objects.filter(source_model='cash', source_id=cash.pk, debit__gt=0).order_by('pk').first().account


def _notes(record):
    record.refresh_from_db()
    return [e for e in (record.comments or {}).get('process', []) if str(e.get('key')).startswith('expense-to-payable:')]


@pytest.fixture
def ap():
    return role_account('accounts_payable')


@pytest.fixture
def bank():
    return role_account('cash')


@pytest.mark.parametrize('posted', [False, True])
def test_the_amount_applied_moves_and_comes_back(vendor, ap, posted):
    cash, receipt = _expense(vendor), _receipt(vendor)
    first = list(GlJournal.objects.filter(source_model='cash').order_by('pk').values())
    expense = _expense_account(cash)
    if posted:
        assert journalize_receipt(receipt.pk)['created']
    before = _gl(cash)

    pending = apply_cash_to_receipt(cash.pk, receipt.pk, 153.12)['pending_id']
    assert _gl(cash) == {**before, expense: 46.88, ap: 153.12}
    receipt.refresh_from_db(); cash.refresh_from_db()
    assert receipt.totals['balance'] == 0 and cash.available == Decimal('-46.88')
    assert not Ledger.objects.filter(model_name='cash', org_id=vendor.pk, value_available__lt=0).exists()     # the rest is an expense

    unapply_cash_application(pending, 'wrong bill')
    assert _gl(cash) == before
    receipt.refresh_from_db(); cash.refresh_from_db()
    assert receipt.totals['balance'] == 153.12 and cash.available == Decimal('-200.00')
    assert list(GlJournal.objects.filter(pk__in=[r['id'] for r in first]).order_by('pk').values()) == first


def test_once_the_receipt_posts_the_bill_is_paid_and_the_cost_is_there_once(vendor, ap):
    cash, receipt = _expense(vendor, '-153.12'), _receipt(vendor)
    apply_cash_to_receipt(cash.pk, receipt.pk, 153.12)
    assert journalize_receipt(receipt.pk)['created']
    net = _gl(cash, receipt)
    assert ap not in net and _expense_account(cash) not in {a for a, n in _gl(cash).items()}
    assert sum(n for n in net.values() if n > 0) == 153.12


def test_in_parts(vendor, ap):
    cash, receipt = _expense(vendor), _receipt(vendor)
    expense = _expense_account(cash)
    one = apply_cash_to_receipt(cash.pk, receipt.pk, 100)['pending_id']
    apply_cash_to_receipt(cash.pk, receipt.pk, 53.12)
    assert (_gl(cash)[expense], _gl(cash)[ap]) == (46.88, 153.12)
    unapply_cash_application(one, 'part of it back')
    assert (_gl(cash)[expense], _gl(cash)[ap]) == (146.88, 53.12)


def test_part_of_an_application_taken_off(vendor, ap):
    cash, receipt = _expense(vendor), _receipt(vendor)
    expense = _expense_account(cash)
    pending = Pending.objects.get(pk=apply_cash_to_receipt(cash.pk, receipt.pk, 153.12)['pending_id'])
    reverse_application(pending, 'part of it', amount=Decimal('-53.12'))
    assert (_gl(cash)[expense], _gl(cash)[ap]) == (100.0, 100.0)
    unapply_cash_application(pending.pk, 'the rest')
    assert _gl(cash)[expense] == 200.0 and ap not in _gl(cash)


def test_two_receipts_of_one_purchase_share_a_payment(vendor, ap):
    purchase = _purchase(vendor)
    cash, a, b = _expense(vendor), _receipt(vendor, 80.0, purchase), _receipt(vendor, 70.0, purchase)
    expense = _expense_account(cash)
    first = apply_cash_to_receipt(cash.pk, a.pk, 80)['pending_id']
    apply_cash_to_receipt(cash.pk, b.pk, 70)
    assert (_gl(cash)[expense], _gl(cash)[ap]) == (50.0, 150.0)
    unapply_cash_application(first, 'not this one')
    assert (_gl(cash)[expense], _gl(cash)[ap]) == (130.0, 70.0)
    assert (len(_notes(purchase)), len(_notes(cash)), len(_notes(a)), len(_notes(b))) == (3, 3, 2, 1)


def test_applying_or_saving_again_posts_nothing_twice(vendor):
    cash, receipt = _expense(vendor), _receipt(vendor)
    pending = Pending.objects.get(pk=apply_cash_to_receipt(cash.pk, receipt.pk, 153.12)['pending_id'])
    rows = GlJournal.objects.count()
    pending.save(); apply_receipt_cash_pending(pending)
    cash.refresh_from_db(); cash.save(); receipt.refresh_from_db(); receipt.save()
    assert journalize_cash(cash.pk)['created'] == 0
    assert GlJournal.objects.count() == rows and len(_notes(cash)) == 1


def test_the_receipt_is_deleted_once_the_payment_is_off_it(vendor):
    """One not received yet: a received receipt is corrected, never deleted."""
    cash = _expense(vendor)
    receipt = Receipt.objects.create(vendor_id=vendor.pk, status='open',
                                     totals={'total': 153.12, 'paid': 0.0, 'balance': 153.12})
    before = _gl(cash)
    pending = apply_cash_to_receipt(cash.pk, receipt.pk, 153.12)['pending_id']
    with pytest.raises(CashDoorError, match='Unapply the payment first'):
        with transaction.atomic():
            receipt.delete()
    assert _gl(cash) != before
    unapply_cash_application(pending, 'entered twice')
    receipt.refresh_from_db()
    receipt.delete()
    assert _gl(cash) == before and not Receipt.objects.filter(pk=receipt.pk).exists()


def _owed(vendor, *receipts):
    """What we owe the vendor: their ledger, their summary and the GL's payables say the same."""
    ledger = round(sum(r.value_available for r in Ledger.objects.filter(org_id=vendor.pk, source='AP')), 2)
    payable = [role_account(role, required=False) for role in ('accounts_payable', 'small_stings_payable')]
    net = _gl(*Cash.objects.filter(vendor_id=vendor.pk), *receipts)
    assert ledger == round(-sum(net.get(account, 0) for account in payable), 2)
    vendor.refresh_from_db()
    assert vendor.financial['summary']['in_step'] and vendor.financial['summary']['net'] == ledger
    return ledger


def _cash_row(cash):
    return list(Ledger.objects.filter(model_name='cash', parent_id=cash.pk).values_list('source', 'value_available'))


def test_unjournalizing_the_payment_takes_back_both_entries_and_it_posts_to_the_bill(vendor, ap):
    cash, receipt = _expense(vendor, '-153.12'), _receipt(vendor)
    journalize_receipt(receipt.pk)
    pending = apply_cash_to_receipt(cash.pk, receipt.pk, 153.12)['pending_id']
    run_command(Actor.system(), 'unjournalize', 'cash', cash.pk, {'reason': 'again'})
    assert _gl(cash) == {}
    journalize_cash(cash.pk)
    assert _gl(cash)[ap] == 153.12 and _owed(vendor, receipt) == 0
    rows = GlJournal.objects.count()
    unapply_cash_application(pending, 'wrong bill')            # an advance to the vendor now, not an expense
    assert GlJournal.objects.count() == rows
    assert _cash_row(cash) == [('AP', Decimal('-153.12'))] and _owed(vendor, receipt) == 0


@pytest.mark.parametrize('applied', [153.12, 50.0])
def test_a_payment_posted_to_payables_stays_the_vendors_credit_when_it_is_taken_off(vendor, ap, applied):
    """It lost its ledger row: nothing said it was a payment any more, and the GL kept the payable debit."""
    cash = Cash.objects.create(vendor_id=vendor.pk, amount=Decimal('-153.12'), method='check', status='complete')
    receipt = _receipt(vendor)
    journalize_receipt(receipt.pk)
    pending = apply_cash_to_receipt(cash.pk, receipt.pk, applied)['pending_id']
    journalize_cash(cash.pk)
    assert _gl(cash)[ap] == 153.12 and _owed(vendor, receipt) == 0
    unapply_cash_application(pending, 'wrong bill')
    cash.refresh_from_db()
    cash.save()
    assert _gl(cash)[ap] == 153.12
    assert _cash_row(cash) == [('AP', Decimal('-153.12'))] and _owed(vendor, receipt) == 0


def test_one_payment_of_several_receipts_posts(vendor, ap):
    cash = Cash.objects.create(vendor_id=vendor.pk, amount=Decimal('-100.00'), method='check', status='complete')
    receipts = [_receipt(vendor, 30.0), _receipt(vendor, 20.0)]
    for receipt, amount in zip(receipts, (30, 20)):
        journalize_receipt(receipt.pk)
        apply_cash_to_receipt(cash.pk, receipt.pk, amount)
    assert journalize_cash(cash.pk)['created'] == 2
    assert _gl(cash)[ap] == 100.0 and _owed(vendor, *receipts) == -50.0


@pytest.mark.parametrize('paid, category, rest', [('-50.00', '', None), ('-100.00', '', 'default_expense'),
                                                  ('-100.00', 'prepayment', 'accounts_payable')])
def test_receipts_on_different_payable_accounts_each_get_their_amount(vendor, ap, paid, category, rest):
    """The remainder is where the cash would post unapplied; what is taken off goes back to it."""
    small = role_account('small_stings_payable')
    assert small != ap
    cash = Cash.objects.create(vendor_id=vendor.pk, amount=Decimal(paid), method='check', status='complete', category=category)
    bill, sting = _receipt(vendor, 30.0), _receipt(vendor, 20.0)
    Receipt.objects.filter(pk=sting.pk).update(source_type='small-sting')
    for receipt, amount in ((bill, 30), (sting, 20)):
        assert journalize_receipt(receipt.pk)['created']
        pending = apply_cash_to_receipt(cash.pk, receipt.pk, amount)['pending_id']
    journalize_cash(cash.pk)
    net, rest = _gl(cash), rest and role_account(rest)
    assert net[small] == 20.0 and net[ap] == (80.0 if rest == ap else 30.0)
    assert rest in (None, ap) or net[rest] == 50.0
    assert _owed(vendor, bill, sting) == (-50.0 if rest == ap else 0)
    unapply_cash_application(pending, 'not this one')
    net = _gl(cash)
    assert small not in net and net[rest or ap] == {None: 50.0, ap: 100.0}.get(rest, 70.0)
    assert _owed(vendor, bill, sting) == {None: 0, ap: -50.0}.get(rest, 20.0)


def test_a_prepayment_posted_first_then_applied_to_a_small_sting(vendor, ap):
    """Its own payable account is credited by the receipt, so the amount moves there from accounts payable."""
    small = role_account('small_stings_payable')
    cash = Cash.objects.create(vendor_id=vendor.pk, amount=Decimal('-100.00'), method='check', status='complete',
                               category='prepayment')
    journalize_cash(cash.pk)
    assert _gl(cash)[ap] == 100.0 and _owed(vendor) == -100.0
    sting = _receipt(vendor, 20.0)
    Receipt.objects.filter(pk=sting.pk).update(source_type='small-sting')
    journalize_receipt(sting.pk)
    pending = apply_cash_to_receipt(cash.pk, sting.pk, 20)['pending_id']
    assert (_gl(cash)[ap], _gl(cash)[small], _owed(vendor, sting)) == (80.0, 20.0, -80.0)
    assert small not in _gl(cash, sting)
    unapply_cash_application(pending, 'not this one')
    assert _gl(cash)[ap] == 100.0 and small not in _gl(cash) and _owed(vendor, sting) == -80.0


def test_every_way_in(vendor, ap):
    client = make_authenticated_client()
    ways = [lambda c, r: client.post(f'/wcapi/receipt/{r.pk}/apply_balance/', {'cash_id': c.pk, 'amount': 100}, format='json'),
            lambda c, r: client.post('/wcapi/_manage/', {'action': 'apply_cash_to_receipt', 'params': {
                'cash_id': c.pk, 'receipt_id': r.pk, 'amount': 100}}, format='json')]
    for way in ways:
        cash, receipt = _expense(vendor, '-100.00'), _receipt(vendor, 100.0)
        answer = way(cash, receipt)
        assert answer.status_code == 200, answer.content
        assert _gl(cash)[ap] == 100.0


def test_a_closed_month_refuses_and_changes_nothing(vendor):
    cash, receipt = _expense(vendor), _receipt(vendor)
    today = timezone.now()
    closed = Document.objects.create(name='EOM Close', target_model='eom_close', config={'period': f'{today:%Y-%m}'})
    with pytest.raises(Refused, match='is closed. Reopen it') as e:
        run_command(Actor.system(), 'apply_balance', 'receipt', receipt.pk, {'cash_id': cash.pk, 'amount': 100})
    assert e.value.status == 409
    assert GlJournal.objects.count() == 2 and not Pending.objects.filter(changes__cash_id=cash.pk).exists()
    closed.config = {**closed.config, 'reopened': True}
    closed.save()
    pending = apply_cash_to_receipt(cash.pk, receipt.pk, 100)['pending_id']
    closed.config = {**closed.config, 'reopened': False}
    closed.save()
    rows = GlJournal.objects.count()
    with pytest.raises(ValueError, match='is closed'):
        unapply_cash_application(pending, 'wrong bill')
    receipt.refresh_from_db()
    assert GlJournal.objects.count() == rows and receipt.totals['paid'] == 100


def test_no_payable_account_refuses_and_changes_nothing(vendor, monkeypatch):
    from django.core.exceptions import ValidationError
    cash, receipt = _expense(vendor), _receipt(vendor)

    def missing(*a, **k):
        raise ValidationError('No account is set for accounts payable.')
    monkeypatch.setattr('apps.accounts.services.journalize._payable_account', missing)
    with pytest.raises(ValueError, match='No account is set for accounts payable. Nothing was changed'):
        apply_cash_to_receipt(cash.pk, receipt.pk, 100)
    assert GlJournal.objects.count() == 2 and not Pending.objects.filter(changes__cash_id=cash.pk).exists()


@pytest.mark.parametrize('category, post', [('', False), ('prepayment', False), ('prepayment', True)])
def test_a_payment_that_is_no_expense_moves_nothing(vendor, category, post):
    cash = Cash.objects.create(vendor_id=vendor.pk, amount=Decimal('-100.00'), method='check', status='complete',
                               category=category)
    if post:
        journalize_cash(cash.pk)
    rows = GlJournal.objects.count()
    assert apply_cash_to_receipt(cash.pk, _receipt(vendor, 100.0).pk, 100)['applied']
    assert GlJournal.objects.count() == rows and not AliceObservation.objects.exists()


def test_the_notes_and_the_log(vendor, ap):
    client = make_authenticated_client()
    purchase = _purchase(vendor)
    cash, receipt = _expense(vendor), _receipt(vendor, purchase=purchase)
    expense = _expense_account(cash)
    answer = client.post(f'/wcapi/receipt/{receipt.pk}/apply_balance/', {'cash_id': cash.pk, 'amount': 153.12}, format='json')
    assert answer.status_code == 200, answer.content
    pending = Pending.objects.get(changes__cash_id=cash.pk)
    for record in (cash, receipt, purchase):
        note, = _notes(record)
        for said in ('$153.12', expense, ap, cash.ida, receipt.ida, purchase.ida, f'CJ-{cash.ida}'):
            assert said in note['mgs']
        assert note['source'] == 'alice' and note['user_id'] == pending.changes['acted_by'] is not None
    answer = client.post('/wcapi/_manage/', {'action': 'unapply_cash_application', 'params': {
        'pending_id': pending.pk, 'reason': 'wrong bill'}}, format='json')
    assert answer.status_code == 200, answer.content
    for record in (cash, receipt, purchase):
        first, second = _notes(record)
        assert 'taken off' in second['mgs'] and second['user_id'] == first['user_id']
    applied, undone = AliceObservation.objects.filter(dedup_key__startswith='expense-to-payable:').order_by('pk')
    assert {k: [e['id'] for e in v] for k, v in applied.refs['links'].items()} == {'cash': [cash.pk], 'receipt': [receipt.pk], 'purchase': [purchase.pk]}
    assert (applied.config['amount'], applied.target_model, applied.record_id) == (153.12, 'cash', cash.pk)
    assert 'taken off' in undone.message


def test_alice_asks_only_about_what_is_still_an_expense(vendor):
    cash, receipt = _expense(vendor), _receipt(vendor)
    _receipt(vendor, 46.88)
    apply_cash_to_receipt(cash.pk, receipt.pk, 153.12)
    out = check_expense_for_a_bill()
    assert (out['counted_twice'], out['possible_bills']) == (0, 1)
    assert '$46.88, posted as an expense' in AliceObservation.objects.get(dedup_key__startswith='expense_for_bill_').message
