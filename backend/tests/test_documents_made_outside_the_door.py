"""A document made outside the save door says its security_level (Bill, 2026-09-23: a new record
starts where its creator can see it). The door stamps it; a model's own create leaves the column
default, 0, which only an admin sees, and the document's lines with it.
"""
import ast
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from apps.orgs.models import Customer, Vendor
from apps.products.models import Item
from apps.transactions.models import Invoice, InvoiceLine, Order, OrderLine

DOCUMENTS = {'Quote', 'Order', 'Invoice', 'Purchase', 'Receipt', 'WorkOrder', 'Requisition'}
APPS = Path(__file__).resolve().parents[1] / 'apps'


def _unlevelled(source: str) -> list:
    """Lines where a document is made with no security_level: Order(...), or Order.objects.create,
    get_or_create or update_or_create (the level may stand in their defaults)."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if isinstance(f, ast.Attribute) and f.attr in ('create', 'get_or_create', 'update_or_create') \
                and isinstance(f.value, ast.Attribute) and f.value.attr == 'objects':
            f = f.value.value
        name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
        if name not in DOCUMENTS:
            continue
        names = {k.arg for k in node.keywords} | {
            c.value for k in node.keywords if k.arg == 'defaults'
            for c in ast.walk(k.value) if isinstance(c, ast.Constant)}
        if 'security_level' not in names:
            found.append(node.lineno)
    return found


def test_no_code_makes_a_document_without_a_level():
    """It reads the model's name, so a document made through get_model() is not seen here."""
    missing = [f'{path.relative_to(APPS.parent)}:{line}' for path in sorted(APPS.rglob('*.py'))
               if not {'tests', 'migrations'} & set(path.parts) and not path.name.startswith('test')
               for line in _unlevelled(path.read_text())]
    assert missing == [], 'give it security_level=new_record_level(<model>), or make it through save_record'


@pytest.mark.parametrize('source,found', [
    ("Order.objects.create(status='x')", [1]),
    ('models.Invoice(status=1)', [1]),
    ('Quote.objects.get_or_create(ida=1, defaults={"status": 2})', [1]),
    ('Quote.objects.get_or_create(ida=1, defaults={"security_level": 1})', []),
    ('Order.objects.create(security_level=1)', []),
    ('OrderLine.objects.create(order=o)\nOrder.objects.filter(pk=1)', []),
])
def test_the_check_sees_what_it_should(source, found):
    assert _unlevelled(source) == found


def _levels(doc):
    return doc.security_level, set(doc.lines.values_list('security_level', flat=True))


@pytest.mark.django_db
def test_a_finance_charge_invoice_is_seen_by_staff(monkeypatch):
    from apps.accounts.models import Ledger
    from apps.accounts.services import finance_charges
    customer = Customer.objects.create(company='Late Co')
    late = Invoice.objects.create(customer_id=customer.pk, terms='N30', security_level=1)
    InvoiceLine.objects.create(invoice=late, item={'description': 'Work'}, quantity={'active': 1},
                               price={'unit': 1000.0})
    Ledger.objects.filter(model_name='invoice', parent_id=late.pk).update(
        dt_due=datetime.now(timezone.utc) - timedelta(days=90))
    monkeypatch.setattr(finance_charges, 'receivables_config', lambda: {
        'finance_charge_pct': 1.5, 'finance_charge_grace_days': 10, 'finance_charge_minimum': 1,
        'finance_charge_term': 'N30'})
    monkeypatch.setattr('apps.accounts.services.journalize.journalize_invoice', lambda pk: {})
    out = finance_charges.assess_finance_charges(as_of=date.today())
    made = Invoice.objects.get(ida=out['charged'][0]['invoice'])
    assert _levels(made) == (1, {1})


@pytest.fixture
def order(db):
    vendor = Vendor.objects.create(company='Maker')
    item = Item.objects.create(name='Widget', sku='W-1', vendor_id=vendor.pk, security_level=1)
    customer = Customer.objects.create(company='Buyer')
    order = Order.objects.create(customer_id=customer.pk, vendor_id=vendor.pk, security_level=1)
    OrderLine.objects.create(order=order, item_fk=item, item={'item_id': item.pk}, quantity={'active': 2},
                             price={'unit': 10.0})
    order.lines.update(commission={'total': 2.0})
    return order


def test_a_vendors_part_of_a_split_order_is_seen_by_staff(order, monkeypatch):
    """The row lock is left out: PostgreSQL refuses it over the nullable item join, so the split itself
    cannot run today (found 2026-12-20)."""
    from django.db.models import QuerySet
    monkeypatch.setattr(QuerySet, 'select_for_update', lambda self, *a, **k: self)
    from apps.transactions.services.fulfillment.fulfillment_split import split_order_by_vendor
    assert split_order_by_vendor(order.pk)['vendor_orders']
    assert _levels(Order.objects.exclude(pk=order.pk).get()) == (1, {1})


def test_a_commission_invoice_is_seen_by_staff(order):
    from apps.transactions.services.fulfillment.fulfillment_split import create_commission_invoice
    made = Invoice.objects.get(pk=create_commission_invoice(order.pk)['invoice_id'])
    assert _levels(made) == (1, {1})
