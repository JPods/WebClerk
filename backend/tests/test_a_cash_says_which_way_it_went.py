"""A cash says which way its money went: what it is for implies it, or the save asks (review of cashlines, M1)."""
import importlib
from decimal import Decimal

import pytest
from django.db import connection

from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.orgs.models import Customer, Vendor
from apps.transactions.models import Cash, Invoice, InvoiceLine, Order, Purchase, Receipt, ReceiptLine
from tests.command_roles import login

pytestmark = pytest.mark.django_db
turn = importlib.import_module('apps.transactions.migrations.0085_a_cash_amount_is_positive')


def _save(**data):
    return Cash.objects.get(pk=save_record(Actor.system(), {'model_name': 'cash', **data}).obj_id)


def _invoice(total=60):
    invoice = Invoice.objects.create(customer_id=Customer.objects.create(company='Ann').pk, status='released',
                                     finance={'sales_tax_rate': 0})
    InvoiceLine.objects.create(invoice=invoice, item={'description': 'W'}, quantity={'active': 1 if total > 0 else -1},
                               price={'unit': abs(total)})
    invoice.refresh_from_db()
    return invoice


def _receipt(total=60):
    receipt = Receipt.objects.create(vendor_id=Vendor.objects.create(company='Mill').pk)
    ReceiptLine.objects.create(receipt=receipt, item={'description': 'F'}, quantity={'active': 1 if total > 0 else -1},
                               cost={'unit': abs(total)})
    receipt.refresh_from_db()
    return receipt


def _what_it_is_for(kind):
    return {'card': lambda: {'purpose': 'connection-payservice', 'invoice_id': _invoice().pk},
            'invoice': lambda: {'invoice_id': _invoice().pk},
            'credit memo': lambda: {'invoice_id': _invoice(-60).pk},
            'receipt': lambda: {'receipt_id': _receipt().pk},
            'vendor credit': lambda: {'receipt_id': _receipt(-60).pk},
            'purchase': lambda: {'purchase_id': Purchase.objects.create().pk},
            'prepayment': lambda: {'category': 'prepayment', 'vendor_id': Vendor.objects.create(company='Mill').pk},
            'order': lambda: {'parent_model': 'order', 'parent_id': Order.objects.create().pk},
            'customer': lambda: {'customer_id': Customer.objects.create(company='Ann').pk},
            'vendor': lambda: {'vendor_id': Vendor.objects.create(company='Mill').pk},
            'nothing': dict}[kind]()


WAYS = {'card': 'cash-in', 'invoice': 'cash-in', 'credit memo': 'cash-out', 'receipt': 'cash-out',
        'vendor credit': 'cash-in', 'purchase': 'cash-out', 'prepayment': 'cash-out', 'order': 'cash-in',
        'customer': 'cash-in', 'vendor': '', 'nothing': ''}


@pytest.mark.parametrize('kind', WAYS)
def test_what_a_cash_is_for_says_which_way_it_went_or_the_save_asks(kind):
    held, way = _what_it_is_for(kind), WAYS[kind]
    amount = {} if kind == 'card' else {'amount': '25.00'}
    if way:
        assert _save(**held, **amount).type == way
        return
    with pytest.raises(Refused) as refused:
        _save(**held, **amount)
    assert refused.value.code == 'cash_type_required' and 'cash-out' in refused.value.message
    assert ('vendor' in refused.value.message) == (kind == 'vendor')
    assert _save(**held, **amount, type='cash-out').signed_amount == -25


def test_an_empty_draft_is_asked_when_it_is_filled():
    draft = _save()
    assert draft.type == ''
    vendor = Vendor.objects.create(company='Mill')
    with pytest.raises(Refused) as refused:
        _save(id=draft.pk, vendor=vendor.pk, amount='60.00')
    assert refused.value.code == 'cash_type_required'
    assert _save(id=draft.pk, vendor=vendor.pk, amount='60.00', type='cash-out').signed_available == -60


def _as_stored_before(**held):
    """A Cash as the release before stored it with no amount: its column default was cash-out."""
    cash = Cash.objects.create(amount=0, **held)
    Cash.objects.filter(pk=cash.pk).update(type='cash-out')
    return cash


def _drop_the_constraint():
    with connection.cursor() as cursor:
        cursor.execute('SET CONSTRAINTS ALL IMMEDIATE')
        cursor.execute('ALTER TABLE transactions_cash DROP CONSTRAINT cash_amount_is_positive')


@pytest.mark.parametrize('kind', WAYS)
def test_the_migration_reads_an_empty_ones_direction_by_the_same_rule_and_names_it(kind):
    cash = _as_stored_before(**_what_it_is_for(kind))
    _drop_the_constraint()
    was = Cash.objects.get(pk=cash.pk).version
    _out, _positive, empty = turn.turn_amounts(Cash)
    assert [(pk, way) for pk, way, _why in empty] == [(cash.pk, WAYS[kind])] and empty[0][2]
    cash.refresh_from_db()
    assert cash.type == WAYS[kind] == cash.implied_type()
    assert cash.version == was + (WAYS[kind] != 'cash-out')
    if cash.type != 'cash-out':
        assert turn.turn_amounts(Cash) == (0, 0, [])


def test_the_migration_leaves_an_empty_one_that_was_told_cash_in():
    cash = Cash.objects.create(amount=0, type='cash-in', vendor_id=Vendor.objects.create(company='Mill').pk)
    _drop_the_constraint()
    assert turn.turn_amounts(Cash) == (0, 0, [])
    cash.refresh_from_db()
    assert cash.type == 'cash-in'


@pytest.mark.parametrize('converted', [True, False])
def test_a_card_payment_in_flight_across_the_release_settles(converted):
    from apps.transactions.services.cash.cash_commands import record_outcome
    invoice = _invoice(60)
    cash = _as_stored_before(invoice_id=invoice.pk, customer_id=invoice.customer_id, method='card', status='processing',
                             purpose='connection-payservice',
                             metadata={'payservice': {'amount': 60.0, 'fee': 0.0, 'charge': 60.0}})
    if converted:
        _drop_the_constraint()
        turn.turn_amounts(Cash)
    record_outcome(cash.pk, state='succeeded', txn={'token': 'tok1', 'succeeded': True})
    cash.refresh_from_db(), invoice.refresh_from_db()
    assert (cash.type, invoice.totals['balance']) == ('cash-in', 0)


def test_an_empty_draft_filled_after_the_release_is_money_received():
    cash = _as_stored_before(customer_id=Customer.objects.create(company='Ann').pk, status='pending')
    _drop_the_constraint()
    turn.turn_amounts(Cash)
    save_record(Actor.system(), {'model_name': 'cash', 'id': cash.pk, 'amount': '25.00', 'method': 'check'})
    cash.refresh_from_db()
    assert (cash.type, cash.signed_amount) == ('cash-in', Decimal('25'))


def test_the_lists_that_mix_both_directions_say_which():
    from apps.accounts.services.accounting_dashboard import get_journal_exceptions
    from apps.products.services.inventory.inventory_flight_sim import _get_cash_rows
    memo = _invoice(-60)
    refund = Cash.objects.create(invoice_id=memo.pk, customer_id=memo.customer_id, amount=Decimal('40'), method='check',
                                 status='complete')
    row = _get_cash_rows([{'type': 'invoice_line', 'record_id': memo.pk}])[0]
    assert (row['values']['amount'], row['values']['available']) == ('-$40.00', '-$40.00')
    said = get_journal_exceptions()
    (listed,) = [r for rows in said.values() if isinstance(rows, list) for r in rows
                 if r.get('model') == 'cash' and r['id'] == refund.pk]
    assert (listed['type'], listed['amount']) == ('cash-out', 40.0)
    answer = login('accounting', is_staff=True)[1].get(f'/wcapi/cash/{refund.pk}/status/')
    assert answer.status_code == 200 and answer.json()['type'] == 'cash-out'
