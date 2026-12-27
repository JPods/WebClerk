"""invoice~apply_balance moves only payments its caller could change by a save (review change 2).

The rule "oldest" picked every payment of the invoice's customer, whoever asked: a rep, who has
no access to cash, and an agent, who may only read it, applied a customer's whole credit and
were shown the payment's id and amount. Naming the payment was already refused; leaving the rule
out was not.
"""
from decimal import Decimal

import re
import pytest

from apps.orgs.models import OrgBase
from apps.transactions.models import Cash, Invoice, InvoiceLine
from apps.transactions.services.pricing.totals_compute import recalculate_totals
from tests.command_roles import login, rep_of, result, run, shipped_access  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def owed(shipped_access):
    buyer = OrgBase.objects.create(company='Owing Buyer', org_type='customer', is_active=True,
                                   security_level=1)
    invoice = Invoice.objects.create(customer_id=buyer.pk, finance={'sales_tax_rate': 0}, security_level=1)
    InvoiceLine.objects.create(invoice=invoice, quantity={'active': 1},
                               price={'unit': 100.0, 'precision': 2}, cost={'unit': 0})
    recalculate_totals(invoice.pk, 'invoice')
    payment = Cash.objects.create(amount=Decimal('60.00'), customer_id=buyer.pk, security_level=1)
    return buyer, invoice, payment


def _untouched(invoice, payment):
    invoice.refresh_from_db()
    payment.refresh_from_db()
    return payment.available == Decimal('60.00') and not (invoice.totals or {}).get('received')


@pytest.mark.parametrize('role', ['rep', 'agent'])
@pytest.mark.parametrize('body', [{}, {'rule': 'oldest'}])
def test_the_oldest_rule_is_refused_to_a_role_that_may_not_change_payments(owed, role, body):
    buyer, invoice, payment = owed
    _person, client = rep_of(buyer) if role == 'rep' else login('agent')

    refused = run(client, 'invoice', invoice.pk, 'apply_balance', body)

    assert refused.status_code == 403, refused.content
    assert refused.json()['error']['code'] == 'edit_not_permitted'
    assert 'cash' in refused.json()['message']                  # the refusal says what it would change
    # As a whole number: payment 3 is not the 3 in 403.
    assert str(payment.pk) not in set(re.findall(r'\d+', refused.content.decode())) - {str(invoice.pk)}
    assert _untouched(invoice, payment)


def test_the_oldest_rule_uses_only_the_payments_in_the_callers_rows(owed):
    """A role that edits cash, on its own rows: the rule takes those and leaves the others."""
    from apps.core.models import Setting
    from apps.core.services import access
    buyer, invoice, payment = owed
    person, client = login('sales')
    mine = Cash.objects.create(amount=Decimal('25.00'), customer_id=buyer.pk, contact_id=person.pk,
                               security_level=1)
    setting = Setting.objects.get(purpose='wc:model', parent_model='cash')
    acc = setting.config['access']
    acc['roles']['sales'] = {**acc['roles']['sales'], 'scope': {'contact_id': '$user.contact_id'}}
    setting.save()
    access.clear_cache()

    answer = result(run(client, 'invoice', invoice.pk, 'apply_balance'))

    assert [a['cash_id'] for a in answer['applied']] == [mine.pk]
    payment.refresh_from_db()
    assert payment.available == Decimal('60.00')                # the payment outside their rows stands
    invoice.refresh_from_db()
    assert invoice.totals['received'] == 25.0


def test_those_who_keep_the_books_still_apply_a_customers_money(owed):
    buyer, invoice, payment = owed
    _person, client = login('accounting')

    answer = result(run(client, 'invoice', invoice.pk, 'apply_balance'))

    assert answer['applied'] == [{'cash_id': payment.pk, 'amount': 60.0, 'state': 'applied'}]
    assert (answer['received'], answer['balance']) == (60.0, 40.0)
