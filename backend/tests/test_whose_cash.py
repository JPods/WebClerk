"""Whose cash it is, asked once (terms_ledger.cash_account_of): the Statement, the customer screen's
figures, the Aging Report, Aged Receivables and the AR ledger show the same money."""
from decimal import Decimal

import pytest
from django.db.models import Sum

from apps.accounts.models import GlJournal, Ledger
from apps.accounts.services.aged_receivables import NO_CUSTOMER, customer_statement
from apps.accounts.services.chart import role_account
from apps.accounts.services.journalize import journalize_cash
from apps.accounts.services.ledger_balance import compute_org_summary
from apps.core.views.manage_view import _get_receivable_aging
from apps.orgs.models import OrgBase, Vendor
from apps.transactions.models import Cash, InvoiceLine
from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice
from tests.helpers.auth import make_authenticated_client
from tests.test_customer_unapplied import _invoice, customer, receivables  # noqa: F401  (receivables: autouse)
from tests.test_vendor_prepayment import _receipt, _use
from tests.helpers.cash import flow

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]


def _cash(amount, **fields):
    return Cash.objects.create(**flow(amount), method='check', status='complete', **fields)


@pytest.fixture
def vendor():
    return Vendor.objects.create(company='Refunding Vendor')


def _agree(org, owed, unapplied, name=None):
    """One org's open documents and unapplied money, in every place; and the totals of all."""
    org_id = org and org.pk
    net = owed - unapplied

    rows = Ledger.objects.filter(source='AR', org_id=org_id)
    by_kind = {kind: float(rows.filter(model_name=kind).aggregate(n=Sum('value_available'))['n'] or 0)
               for kind in ('invoice', 'cash')}
    assert by_kind == {'invoice': owed, 'cash': -unapplied}, 'the AR ledger'

    reply = make_authenticated_client().get('/wcapi/reports/aged_receivables/').json()['data']
    mine = next((c for c in reply['customers'] if c['id'] == org_id), None)
    if not owed and not unapplied:
        assert mine is None or not mine['balance_due'], 'the Aging Report'
    else:
        assert (mine['aged'], mine['aging']['credits'], mine['balance_due']) == (owed, -unapplied, net), \
            'the Aging Report'
        assert mine['company'] == (name or org.company)

    aged = _get_receivable_aging({})
    ours = [r['total'] for r in aged['rows'] if r['org_id'] == org_id]
    assert sum(ours) == net, 'Aged Receivables'
    whole = float(Ledger.objects.filter(source='AR').aggregate(n=Sum('value_available'))['n'] or 0)
    assert aged['totals']['total'] == reply['grand_totals']['balance_due'] == whole, 'the totals'

    if org is None:
        return
    statement = customer_statement(org_id)['statement']
    assert (statement['credits'], statement['balance_due']) == (-unapplied, net), 'the Statement'
    summary = compute_org_summary(org_id)
    assert (summary.unapplied_cash, summary.net, summary.in_step) == (unapplied, net, True), summary.mismatches
    org = OrgBase.objects.get(pk=org_id)
    if org.org_type == 'customer':
        screen = org.financial['customer']
        assert (screen['balances']['due'], screen['deposits']['unapplied'], org.financial['summary']['net']) \
            == (owed, unapplied, net), "the customer screen's figures"


def test_received(customer):  # noqa: F811
    _cash('100.00', customer_id=customer.pk)
    _agree(customer, 0.0, 100.0)


def test_paid_out(customer):  # noqa: F811
    _cash('-30.00', customer_id=customer.pk)
    _agree(customer, 0.0, -30.0)


def test_both(customer):  # noqa: F811
    _cash('100.00', customer_id=customer.pk)
    _cash('-30.00', customer_id=customer.pk)
    _agree(customer, 0.0, 70.0)


def test_through_an_invoice_only(customer):  # noqa: F811
    _cash('25.00', invoice=_invoice(customer, 60.0))
    _agree(customer, 60.0, 25.0)


def test_a_credit_memo(customer):  # noqa: F811
    _invoice(customer, 60.0), _invoice(customer, -20.0)
    _agree(customer, 40.0, 0.0)


def test_an_overpaid_invoice(customer):  # noqa: F811
    invoice, cash = _invoice(customer, 60.0), _cash('60.00', customer_id=customer.pk)
    assert apply_cash_to_invoice(cash.pk, invoice.pk, Decimal('60'))['applied']
    line = InvoiceLine.objects.get(invoice=invoice)
    line.price = {**line.price, 'unit': 45.0}
    line.save()
    _agree(customer, -15.0, 0.0)


def test_no_customer():
    _cash('17.00')
    _agree(None, 0.0, 17.0, name=NO_CUSTOMER)


def test_a_vendors_refund_is_a_receivable_under_the_vendors_name(vendor):
    """It posts to accounts receivable, as all cash received does, so it stays in that total."""
    cash = _cash('40.00', vendor_id=vendor.pk)
    journalize_cash(cash.pk)
    posted = {r.account: (float(r.debit or 0), float(r.credit or 0))
              for r in GlJournal.objects.filter(source_model='cash', source_id=cash.pk)}
    assert posted == {role_account('undeposited_funds'): (40.0, 0.0), role_account('accounts_receivable'): (0.0, 40.0)}
    _agree(vendor, 0.0, 40.0)
    _agree(None, 0.0, 0.0)


def test_a_customer_on_a_vendors_refund_keeps_it(customer, vendor):  # noqa: F811
    _cash('40.00', vendor_id=vendor.pk, customer_id=customer.pk)
    _agree(customer, 0.0, 40.0)
    _agree(vendor, 0.0, 0.0)


@pytest.mark.parametrize('how', ['prepayment', 'receipt'])
def test_cash_that_pays_a_vendor_is_the_vendors_though_it_names_a_customer(customer, vendor, how):  # noqa: F811
    cash = _cash('-100.00', vendor_id=vendor.pk, customer_id=customer.pk,
                 category='prepayment' if how == 'prepayment' else '')
    if how == 'receipt':
        _use(cash, _receipt(vendor, 60.0), 60)
    left = {'prepayment': -100.0, 'receipt': -40.0}[how]
    assert list(Ledger.objects.filter(model_name='cash', parent_id=cash.pk)
                .values_list('source', 'org_id', 'value_available')) == [('AP', vendor.pk, left)]
    _agree(customer, 0.0, 0.0)
    _agree(vendor, 0.0, 0.0)
