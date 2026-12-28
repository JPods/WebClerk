"""The collections figures are the ones the ledger stores (L2b-019): the credit limit and what is not yet late were
read from places nothing writes, so every customer had no limit and no current balance."""
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.accounts.models import Ledger
from apps.accounts.services.collections_dashboard import _get_dso_current, _get_top_past_due, get_customer_health
from apps.accounts.services.ledger_balance import update_org_balances
from apps.orgs.models import Customer
from apps.transactions.models import Invoice, InvoiceLine

pytestmark = pytest.mark.django_db


def _invoice(buyer, total, days_late):
    invoice = Invoice.objects.create(customer_id=buyer.pk, terms='N30', status='released', finance={'sales_tax_rate': 0})
    InvoiceLine.objects.create(invoice=invoice, item={'description': 'Work'}, quantity={'active': 1}, price={'unit': total})
    Ledger.objects.filter(model_name='invoice', parent_id=invoice.pk).update(
        dt_due=timezone.now() - timedelta(days=days_late))


def test_health_past_due_and_receivables():
    buyer = Customer.objects.create(company='Ann', financial={'customer': {'credit': {'limit': 1000}}})
    _invoice(buyer, 100.0, -40), _invoice(buyer, 30.0, -5), _invoice(buyer, 20.0, 10)
    buyer.refresh_from_db()
    update_org_balances(buyer)

    said = get_customer_health(buyer.pk)
    assert said['aging'] == {'current': 130.0, 'past_1_30': 20.0, 'past_31_60': 0.0, 'past_61': 0.0, 'balance_due': 150.0}
    assert (said['credit_limit'], said['available_credit'], said['health_score']) == (1000.0, 850.0, 'yellow')
    assert [(r['ida'], r['balance_due']) for r in _get_top_past_due()] == [(buyer.ida, 20.0)]
    assert _get_dso_current()['total_ar'] == 150.0
