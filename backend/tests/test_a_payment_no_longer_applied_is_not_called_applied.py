"""A payment that was applied and then unapplied is not told "it has been applied" (browser pass m21, defect 20).

The steps (P3, after P2): accounting takes a payment against an invoice, unapplies it with a reason, then opens the
payment and sets status hold. The save is refused, as it was; the refusal said "is settled: it has been applied …
Unapply it and apply it there", of a payment with nothing applied. It now says what is so and what can be done. One
still applied is told what it was told.
"""
from decimal import Decimal

import pytest

from apps.orgs.models import Customer
from apps.transactions.models import Cash, Invoice, InvoiceLine
from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice
from tests.command_roles import login, result, run, shipped_access  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]


def _applied():
    buyer = Customer.objects.create(company='ZZ M24 Payer', security_level=1)
    cash = Cash.objects.create(customer=buyer, amount=Decimal('100.00'), method='check', status='complete', security_level=1)
    invoice = Invoice.objects.create(customer=buyer, terms='N30', status='released', security_level=1)
    InvoiceLine.objects.create(invoice=invoice, item={'description': 'Work'}, quantity={'active': 1}, price={'unit': 60})
    assert apply_cash_to_invoice(cash.pk, invoice.pk, Decimal('60'))['applied']
    return cash, invoice


def _hold(client, cash):
    version = Cash.objects.values_list('version', flat=True).get(pk=cash.pk)
    return client.put(f'/wcapi/cash/{cash.pk}/', {'version': version, 'status': 'hold'}, format='json')


def test_one_still_applied_is_told_it_has_been_applied(shipped_access):  # noqa: F811
    cash, _invoice = _applied()
    refused = _hold(login('accounting')[1], cash)
    assert refused.status_code == 409 and refused.json()['error']['code'] == 'cash_settled'
    assert 'is settled: it has been applied, so its status cannot be changed by a save.' in refused.json()['message']
    assert 'Unapply it and apply it there' in refused.json()['message']


def test_one_unapplied_again_is_told_so_and_is_not_told_to_unapply(shipped_access):  # noqa: F811
    cash, invoice = _applied()
    _person, client = login('accounting')
    application = result(run(client, 'cash', cash.pk, 'applied'))['applications'][0]['application']
    result(run(client, 'cash', cash.pk, 'unapply', {'application': application, 'reason': 'applied to the wrong invoice'}))

    refused = _hold(client, cash)

    assert refused.status_code == 409 and refused.json()['error']['code'] == 'cash_settled'
    said = refused.json()['message']
    assert 'it has been applied' not in said and 'Unapply it' not in said
    assert said.endswith(f'Cash {cash.ida or cash.pk} is settled: it was applied and then unapplied, so its status cannot be '
                         'changed by a save. To pay a document with it, apply it there (Apply Cash); to take it back, '
                         'cancel or delete it.')
