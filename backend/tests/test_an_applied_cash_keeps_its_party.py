"""Whose a Cash is, and its kind, do not change while it is applied (L2b-043)."""
from decimal import Decimal

import pytest

from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.orgs.models import Customer
from apps.transactions.models import Cash, Invoice, InvoiceLine
from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice, unapply_cash_application

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]


@pytest.fixture
def owner(django_user_model):
    user = django_user_model.objects.create_superuser(
        email='cash-lock@example.com', password=None, name_first='Ca', name_last='Sh', username='')
    return Actor(user=user, kind='user')


def _cash(**more):
    return Cash.objects.create(**{'customer': Customer.objects.create(company='Buyer'), 'amount': Decimal('100'),
                                  'method': 'check', 'status': 'complete', **more})


def _save(actor, cash, **values):
    cash.refresh_from_db()
    return save_record(actor, {'id': cash.pk, 'version': cash.version, **values}, model_key='cash')


def _applied(cash):
    invoice = Invoice.objects.create(customer=cash.customer, terms='N30', status='released')
    InvoiceLine.objects.create(invoice=invoice, item={'description': 'Work'}, quantity={'active': 1}, price={'unit': 60})
    return invoice, apply_cash_to_invoice(cash.pk, invoice.pk, Decimal('60'))['pending_id']


def test_an_applied_cash_keeps_its_customer_and_its_method(owner):
    cash, other = _cash(), Customer.objects.create(company='Other')
    invoice, pending = _applied(cash)
    first = cash.customer_id
    for values in ({'customer_id': other.pk}, {'method': 'write-off'}):
        with pytest.raises(Refused, match='Unapply it first') as refused:
            _save(owner, cash, **values)
        assert refused.value.code == 'cash_applied' and f'invoice {invoice.pk}' in refused.value.message
    cash.refresh_from_db()
    assert (cash.customer_id, cash.method) == (first, 'check')

    unapply_cash_application(pending, reason='wrong customer')
    _save(owner, cash, customer_id=other.pk)                      # as the message said
    cash.refresh_from_db()
    assert cash.customer_id == other.pk
