"""An org's last sale and last purchase are read from its documents, and cleared when none is left
(Q434: customer 5696 kept last_sale_amount -50.00 after its only invoice was deleted)."""
import pytest

from apps.accounts.services.ledger_balance import update_org_balances
from apps.orgs.models import Customer, OrgBase, Vendor
from apps.transactions.models import Invoice, InvoiceLine, Purchase, PurchaseLine
from apps.transactions.services.pricing.totals_compute import recalculate_totals

pytestmark = pytest.mark.django_db


def _invoice(customer, price):
    invoice = Invoice.objects.create(customer_id=customer.pk, finance={'sales_tax_rate': 0})
    InvoiceLine.objects.create(invoice=invoice, quantity={'active': 1},
                               price={'unit': price, 'precision': 2}, cost={'unit': 0})
    recalculate_totals(invoice.pk, 'invoice')
    return invoice


def _purchase(vendor, cost):
    purchase = Purchase.objects.create(vendor_id=vendor.pk)
    PurchaseLine.objects.create(purchase=purchase, quantity={'active': 1, 'staged': 1}, cost={'unit': cost})
    recalculate_totals(purchase.pk, 'purchase')
    return purchase


def _sales(org):
    sales = OrgBase.objects.get(pk=org.pk).financial['customer']['sales']
    return sales['dt_last_sale'], sales['last_sale_amount']


def _purchases(org):
    update_org_balances(OrgBase.objects.get(pk=org.pk))
    bought = OrgBase.objects.get(pk=org.pk).financial['vendor']['purchases']
    return bought['dt_last_purchase'], bought['last_purchase_amount']


def test_deleting_the_only_invoice_clears_the_last_sale():
    customer = Customer.objects.create(company='Maybe')
    invoice = _invoice(customer, 50)
    update_org_balances(OrgBase.objects.get(pk=customer.pk))
    when, amount = _sales(customer)
    assert when and amount == 50.0
    invoice.delete()                         # the delete itself recomputes the customer
    assert _sales(customer) == (None, 0.0)


def test_deleting_the_last_invoice_goes_back_to_the_one_before():
    customer = Customer.objects.create(company='Twice')
    first, second = _invoice(customer, 20), _invoice(customer, 50)
    Invoice.objects.filter(pk=first.pk).update(dt_created=second.dt_created - 86_400_000)
    update_org_balances(OrgBase.objects.get(pk=customer.pk))
    assert _sales(customer)[1] == 50.0
    second.delete()
    when, amount = _sales(customer)
    assert when and amount == 20.0


def test_a_vendor_with_no_purchase_left_has_no_last_purchase():
    vendor = Vendor.objects.create(company='Supplier')
    purchase = _purchase(vendor, 30)
    when, amount = _purchases(vendor)
    assert when and amount == 30.0
    purchase.delete()
    assert _purchases(vendor) == (None, 0.0)
