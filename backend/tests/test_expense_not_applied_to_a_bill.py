"""A vendor payment already posted as an expense is not applied to a bill: the cost would be counted
twice (Bill, 2026-12-20, Q420). The message says what to do, and doing it works."""
from decimal import Decimal

import pytest

from apps.accounts.services.journalize import expense_postings, journalize_cash
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.core.services.verbs import run_command
from apps.orgs.models import Vendor
from apps.transactions.models import Cash, Receipt, ReceiptLine
from apps.transactions.services.cash.cash_pending import unapply_cash_application
from apps.transactions.services.cash.cash_pending_receipt import apply_cash_to_receipt
from tests.helpers.auth import make_authenticated_client

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]
WORDS = 'already posted as an expense'


@pytest.fixture
def vendor():
    return Vendor.objects.create(company='Checkbook Vendor')


def _cash(vendor, category=''):
    return Cash.objects.create(vendor_id=vendor.pk, amount=Decimal('-100.00'), method='check',
                               status='complete', category=category)


def _receipt(vendor):
    receipt = Receipt.objects.create(vendor_id=vendor.pk, terms='N30')
    ReceiptLine.objects.create(receipt=receipt, item={'description': 'Parts'}, quantity={'active': 1},
                               cost={'unit': 100.0})
    receipt.refresh_from_db()
    return receipt


def _open(receipt):
    receipt.refresh_from_db()
    return receipt.totals['balance']


def test_refused_at_every_way_in(vendor):
    cash, receipt = _cash(vendor), _receipt(vendor)
    journalize_cash(cash.pk)
    with pytest.raises(ValueError, match=WORDS):
        apply_cash_to_receipt(cash.pk, receipt.pk, 100)
    with pytest.raises(Refused, match=WORDS) as e:                          # the Cash dialog
        run_command(Actor.system(), 'apply_balance', 'receipt', receipt.pk, {'cash_id': cash.pk, 'amount': 100})
    assert e.value.status == 409 and 'mark it as a prepayment' in str(e.value) and 'unjournalize' in str(e.value)
    client = make_authenticated_client()
    api = client.post(f'/wcapi/receipt/{receipt.pk}/apply_balance/', {'cash_id': cash.pk, 'amount': 100}, format='json')
    manage = client.post('/wcapi/_manage/', {'action': 'apply_cash_to_receipt', 'params': {
        'cash_id': cash.pk, 'receipt_id': receipt.pk, 'amount': 100}}, format='json')
    for answer in (api, manage):
        assert answer.status_code >= 400 and WORDS in answer.content.decode(), answer.content
    assert _open(receipt) == 100.0


def test_doing_what_the_message_says_works_and_costs_once(vendor):
    cash, receipt = _cash(vendor), _receipt(vendor)
    journalize_cash(cash.pk)
    run_command(Actor.system(), 'unjournalize', 'cash', cash.pk, {'reason': 'it pays a bill'})
    save_record(Actor.system(), {'model_name': 'cash', 'id': cash.pk, 'category': 'prepayment'})
    journalize_cash(cash.pk)
    assert not expense_postings([cash.pk]).exists()
    assert apply_cash_to_receipt(cash.pk, receipt.pk, 100)['applied'] and _open(receipt) == 0


@pytest.mark.parametrize('category, post', [('', False), ('prepayment', False), ('prepayment', True)])
def test_not_posted_or_a_prepayment_is_applied(vendor, category, post):
    cash, receipt = _cash(vendor, category), _receipt(vendor)
    if post:
        journalize_cash(cash.pk)
    assert apply_cash_to_receipt(cash.pk, receipt.pk, 100)['applied'] and _open(receipt) == 0


def test_a_payment_posted_against_its_bill_is_no_expense_and_can_be_taken_back(vendor):
    cash, receipt = _cash(vendor), _receipt(vendor)
    pending = apply_cash_to_receipt(cash.pk, receipt.pk, 60)['pending_id']
    journalize_cash(cash.pk)
    assert apply_cash_to_receipt(cash.pk, receipt.pk, 40)['applied'] and _open(receipt) == 0
    unapply_cash_application(pending, 'wrong bill')
    assert _open(receipt) == 60.0
