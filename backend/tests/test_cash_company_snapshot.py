"""A cash record takes its customer's address again when the one it holds was taken before the customer
had a contact: 21 of wc_demo's 48 were blank for good (Bill's lead, 2026-12-20)."""
from decimal import Decimal

import pytest

from apps.core.models import Contact
from apps.transactions.models import Cash
from tests.test_settlement_from_journal import _customer

pytestmark = pytest.mark.django_db


def test_a_snapshot_taken_before_the_contact_is_taken_again():
    buyer = _customer('Late Contact')
    cash = Cash.objects.create(amount=Decimal('5.00'), customer_id=buyer.pk)
    assert cash.company['contact_id'] is None and cash.company['attention'] == ''
    contact = Contact.objects.create(name_first='Sage', name_last='Burke', email='sage@late.test',
                                     customer_id=buyer.pk)
    type(buyer).objects.filter(pk=buyer.pk).update(contact_id=contact.pk)
    cash = Cash.objects.get(pk=cash.pk)
    cash.save()
    assert (cash.company['contact_id'], cash.company['attention']) == (contact.pk, 'Sage Burke')
    cash.company['attention'] = 'As it was paid'
    cash.save()
    assert cash.company['attention'] == 'As it was paid', 'a snapshot that is filled is kept'
