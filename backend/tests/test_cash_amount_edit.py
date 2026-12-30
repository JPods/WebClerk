"""Correcting a cash's amount moves what is left to apply with it, by the one formula the applications
use (cash_pending.available_by_journal). It stayed at the amount first typed."""
from decimal import Decimal

import pytest

from apps.core.services.balance_checker import check_cash_available
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.orgs.models import Customer
from apps.transactions.models import Cash, Invoice, InvoiceLine
from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]


def _cash(amount, **fields):
    return Cash.objects.create(**fields, customer=Customer.objects.create(company='Buyer'), amount=Decimal(amount),
                               method='check', status='complete')


@pytest.mark.parametrize('first, then, way', [('100.00', '150.00', 'cash-in'), ('100.00', '80.00', 'cash-in'),
                                              ('30.00', '50.00', 'cash-out')])
def test_available_follows_the_amount(first, then, way):
    cash = _cash(first, type=way)
    for _ in range(2):                                              # saved again, nothing more moves
        save_record(Actor.system(), {'model_name': 'cash', 'id': cash.pk, 'amount': then})
        cash.refresh_from_db()
        assert (cash.amount, cash.available, cash.type) == (Decimal(then), Decimal(then), way)
    assert not check_cash_available(cash_id=cash.pk)


def test_money_already_applied_keeps_its_amount():
    """The door refuses the edit; a correction made in code leaves what was applied as it is."""
    cash = _cash('100.00')
    invoice = Invoice.objects.create(customer=cash.customer, terms='N30', status='released')
    InvoiceLine.objects.create(invoice=invoice, item={'description': 'Work'}, quantity={'active': 1},
                               price={'unit': 60})
    assert apply_cash_to_invoice(cash.pk, invoice.pk, Decimal('60'))['applied']
    with pytest.raises(Refused, match='is settled: it has been applied'):
        save_record(Actor.system(), {'model_name': 'cash', 'id': cash.pk, 'amount': '120.00'})
    cash.refresh_from_db()
    assert (cash.amount, cash.available) == (Decimal('100.00'), Decimal('40.00'))
    cash.amount = Decimal('120.00')
    cash.save()
    cash.refresh_from_db()
    assert cash.available == Decimal('60.00') and not check_cash_available(cash_id=cash.pk)


def test_a_save_that_names_the_amount_writes_available_too():
    cash = _cash('100.00')
    cash.amount = Decimal('70.00')
    cash.save(update_fields=['amount'])
    cash.refresh_from_db()
    assert cash.available == Decimal('70.00')
