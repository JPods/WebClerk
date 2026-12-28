"""Recording, correcting and deleting a payment each write a Pending (Bill, Q557; L2b-042)."""
from decimal import Decimal

import pytest
from django.db import transaction

from apps.core.models import Contact
from apps.core.models.pending import CASH_CHANGE_PURPOSE, Pending
from apps.core.services.balance_checker import check_cash_available
from apps.core.services.caused_by import an_import
from apps.core.services.delete import delete_record
from apps.core.services.door import Actor
from apps.core.services.verbs import run
from apps.orgs.models import Customer
from apps.transactions.models import Cash
from apps.transactions.services.cash.cash_door import CashDoorError

pytestmark = pytest.mark.django_db


def _changes(pk):
    return [p.changes for p in Pending.objects.filter(purpose=CASH_CHANGE_PURPOSE, record_id=str(pk)).order_by('pk')]


def test_a_payment_recorded_corrected_and_deleted_leaves_three_records():
    person = Contact.objects.create(email='till@seller.example', role='admin')
    actor = Actor(user=person)
    buyer = Customer.objects.create(company='Ann')
    pk = run(actor, 'save', 'cash', {'customer': buyer.pk, 'amount': '100.00', 'method': 'check'}).obj_id
    run(actor, 'save', 'cash', {'id': pk, 'method': 'cash'})       # no money changed
    run(actor, 'save', 'cash', {'id': pk, 'amount': '150.00'})
    assert check_cash_available() == []
    delete_record(actor, 'cash', pk)

    said = [(c['event'], c['amount_was'], c['amount'], c['type'], c['acted_by']) for c in _changes(pk)]
    assert said == [('recorded', None, 100.0, 'cash-in', person.pk), ('corrected', 100.0, 150.0, 'cash-in', person.pk),
                    ('deleted', 150.0, 150.0, 'cash-in', person.pk)]
    assert not Pending.objects.filter(purpose=CASH_CHANGE_PURPOSE, dt_processed=0).exists(), 'none waits'


def test_an_empty_cash_records_nothing_until_it_holds_money_and_a_loaded_one_is_history():
    cash = Cash.objects.create(type='cash-in', amount=0)
    assert _changes(cash.pk) == []
    cash.amount = Decimal('20')
    cash.save()
    assert [c['event'] for c in _changes(cash.pk)] == ['recorded']
    with an_import():
        loaded = Cash.objects.create(type='cash-in', amount=Decimal('5'))
    assert _changes(loaded.pk) == []


def test_the_record_is_permanent():
    cash = Cash.objects.create(type='cash-in', amount=Decimal('20'))
    record = Pending.objects.get(purpose=CASH_CHANGE_PURPOSE, record_id=str(cash.pk))
    with pytest.raises(CashDoorError), transaction.atomic():
        record.delete()
    record.changes = {**record.changes, 'amount': 1}
    with pytest.raises(CashDoorError):
        record.save()
