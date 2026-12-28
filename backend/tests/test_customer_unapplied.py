"""A customer's unapplied total counts money paid out to them, with the opposite sign to money received
(Bill, 2026-12-20: "Payments can be negative, that we paid them money that is not in balance with their
account"). The stored figure, the summary, the ledger rows and the statement data read one rule
(terms_ledger.customers_cash)."""
import json
from decimal import Decimal
from pathlib import Path

import pytest

from apps.accounts.models import Ledger
from apps.accounts.services import ledger_balance
from apps.accounts.services.aged_receivables import customer_statement
from apps.core.models import Setting
from apps.core.services.door import Actor
from apps.core.services.save import save_record
from apps.orgs.models import Customer, OrgBase, Vendor
from apps.transactions.models import Cash, Invoice, InvoiceLine
from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice
from tests.helpers.cash import flow

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]


@pytest.fixture(autouse=True)
def receivables():
    from apps.accounts.services.finance_charges import receivables_config
    bundle = json.loads((Path(__file__).resolve().parents[1] / 'settings-bundle.json').read_text())
    shipped = next(s['config']['receivables'] for s in bundle['settings']
                   if 'receivables' in (s.get('config') or {}))
    company = Setting.objects.get(purpose='wc:company_profile')
    Setting.objects.filter(pk=company.pk).update(config={**company.config, 'receivables': shipped})
    assert receivables_config()


@pytest.fixture
def customer():
    return Customer.objects.create(company='Refunded Customer')


def _cash(customer, amount, **fields):
    moved = flow(amount)
    saved = save_record(Actor.system(), {'model_name': 'cash', 'customer': customer.pk, **moved, 'amount': str(moved['amount']),
                                         'method': 'check', 'status': 'complete', **fields})
    return Cash.objects.get(pk=saved.obj_id)


def _invoice(customer, total):
    invoice = Invoice.objects.create(customer_id=customer.pk, terms='N30', status='released')
    InvoiceLine.objects.create(invoice=invoice, item={'description': 'Work'},
                               quantity={'active': 1 if total > 0 else -1}, price={'unit': abs(total)})
    invoice.refresh_from_db()
    assert invoice.totals['total'] == total
    return invoice


def _apply(invoice, cash, amount):
    assert apply_cash_to_invoice(cash.pk, invoice.pk, Decimal(str(amount)))['applied']


def _everywhere(customer, unapplied, owed=0.0):
    """The same figure in every place that shows it."""
    financial = OrgBase.objects.get(pk=customer.pk).financial
    summary, balances = financial['summary'], financial['customer']['balances']
    assert financial['customer']['deposits']['unapplied'] == unapplied
    assert (summary['unapplied_cash'], summary['unapplied_cash_ledger']) == (unapplied, unapplied)
    assert summary['net'] == owed - unapplied and summary['in_step'], summary['mismatches']
    assert (balances['due'], balances['total_exposure']) == (owed, owed - unapplied)
    rows = Ledger.objects.filter(org_id=customer.pk, model_name='cash')
    assert {r.source for r in rows} <= {'AR'}
    assert -sum(float(r.value_available) for r in rows) == unapplied
    statement = customer_statement(customer.pk)['statement']
    assert (statement['credits'], statement['balance_due']) == (-unapplied, owed - unapplied)


def test_received_only(customer):
    _cash(customer, '100.00')
    _everywhere(customer, 100.0)


def test_paid_out_only_raises_what_they_owe(customer):
    cash = _cash(customer, '-30.00')
    assert (cash.type, cash.available) == ('cash-out', Decimal('30.00'))
    _everywhere(customer, -30.0)


def test_received_and_paid_out(customer):
    _cash(customer, '100.00')
    _cash(customer, '-30.00')
    _everywhere(customer, 70.0)


def test_partly_applied_then_in_full(customer):
    """30 paid out against a credit memo of 30: each part applied leaves the unapplied total."""
    _cash(customer, '100.00')
    out = _cash(customer, '-30.00')
    memo = _invoice(customer, -30.0)
    _everywhere(customer, 70.0, owed=-30.0)
    _apply(memo, out, -10)
    _everywhere(customer, 80.0, owed=-20.0)
    _apply(memo, out, -20)
    _everywhere(customer, 100.0, owed=0.0)


def test_money_received_partly_applied_beside_money_paid_out(customer):
    received = _cash(customer, '100.00')
    _cash(customer, '-30.00')
    _apply(_invoice(customer, 60.0), received, 60)
    _everywhere(customer, 10.0)


def test_edited_saved_again_and_deleted(customer):
    _cash(customer, '100.00')
    out = _cash(customer, '-30.00')
    for _ in range(2):
        Cash.objects.get(pk=out.pk).save()
        _everywhere(customer, 70.0)
    save_record(Actor.system(), {'model_name': 'cash', 'id': out.pk, 'amount': '50.00'})
    _everywhere(customer, 50.0)
    Cash.objects.get(pk=out.pk).delete()
    _everywhere(customer, 100.0)


def test_rebuilt_from_the_cash(customer):
    _cash(customer, '100.00')
    _cash(customer, '-30.00')
    Ledger.objects.filter(org_id=customer.pk).delete()
    ledger_balance.rebuild_org_ledgers(OrgBase.objects.get(pk=customer.pk))
    _everywhere(customer, 70.0)


def test_cash_moved_to_another_customer_leaves_the_first(customer):
    other = Customer.objects.create(company='Other Customer')
    out = _cash(customer, '-30.00')
    save_record(Actor.system(), {'model_name': 'cash', 'id': out.pk, 'customer': other.pk})
    _everywhere(other, -30.0)
    _everywhere(customer, 0.0)


def test_cash_that_names_only_the_invoice_is_its_customers(customer):
    Cash.objects.create(invoice=_invoice(customer, 60.0), amount=Decimal('25.00'), method='check',
                        status='complete')
    _everywhere(customer, 25.0, owed=60.0)


def test_money_that_never_moved_and_a_vendors_prepayment_are_not_counted(customer):
    _cash(customer, '-30.00')
    failed = _cash(customer, '100.00')
    Cash.objects.get(pk=failed.pk).mark_as_failed()
    Cash.objects.create(type='cash-out', vendor_id=Vendor.objects.create(company='V').pk, customer_id=customer.pk,
                        amount=Decimal('40.00'), category='prepayment', status='complete', method='check')
    _everywhere(customer, -30.0)
