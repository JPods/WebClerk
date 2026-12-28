"""A cash says which way its money went: what it is for implies it, or the save asks (review of cashlines, M1)."""
import pytest

from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.orgs.models import Customer, Vendor
from apps.transactions.models import Cash, Invoice, InvoiceLine, Order, Purchase, Receipt, ReceiptLine

pytestmark = pytest.mark.django_db


def _save(**data):
    return Cash.objects.get(pk=save_record(Actor.system(), {'model_name': 'cash', **data}).obj_id)


def _invoice(total=60):
    invoice = Invoice.objects.create(customer_id=Customer.objects.create(company='Ann').pk, status='released',
                                     finance={'sales_tax_rate': 0})
    InvoiceLine.objects.create(invoice=invoice, item={'description': 'W'}, quantity={'active': 1 if total > 0 else -1},
                               price={'unit': abs(total)})
    invoice.refresh_from_db()
    return invoice


def _receipt(total=60):
    receipt = Receipt.objects.create(vendor_id=Vendor.objects.create(company='Mill').pk)
    ReceiptLine.objects.create(receipt=receipt, item={'description': 'F'}, quantity={'active': 1 if total > 0 else -1},
                               cost={'unit': abs(total)})
    receipt.refresh_from_db()
    return receipt


def _what_it_is_for(kind):
    return {'card': lambda: {'purpose': 'connection-payservice', 'invoice_id': _invoice().pk},
            'invoice': lambda: {'invoice_id': _invoice().pk},
            'credit memo': lambda: {'invoice_id': _invoice(-60).pk},
            'receipt': lambda: {'receipt_id': _receipt().pk},
            'vendor credit': lambda: {'receipt_id': _receipt(-60).pk},
            'purchase': lambda: {'purchase_id': Purchase.objects.create().pk},
            'prepayment': lambda: {'category': 'prepayment', 'vendor_id': Vendor.objects.create(company='Mill').pk},
            'order': lambda: {'parent_model': 'order', 'parent_id': Order.objects.create().pk},
            'customer': lambda: {'customer_id': Customer.objects.create(company='Ann').pk},
            'vendor': lambda: {'vendor_id': Vendor.objects.create(company='Mill').pk},
            'nothing': dict}[kind]()


WAYS = {'card': 'cash-in', 'invoice': 'cash-in', 'credit memo': 'cash-out', 'receipt': 'cash-out',
        'vendor credit': 'cash-in', 'purchase': 'cash-out', 'prepayment': 'cash-out', 'order': 'cash-in',
        'customer': 'cash-in', 'vendor': '', 'nothing': ''}


@pytest.mark.parametrize('kind', WAYS)
def test_what_a_cash_is_for_says_which_way_it_went_or_the_save_asks(kind):
    held, way = _what_it_is_for(kind), WAYS[kind]
    amount = {} if kind == 'card' else {'amount': '25.00'}
    if way:
        assert _save(**held, **amount).type == way
        return
    with pytest.raises(Refused) as refused:
        _save(**held, **amount)
    assert refused.value.code == 'cash_type_required' and 'cash-out' in refused.value.message
    assert ('vendor' in refused.value.message) == (kind == 'vendor')
    assert _save(**held, **amount, type='cash-out').signed_amount == -25


def test_an_empty_draft_is_asked_when_it_is_filled():
    draft = _save()
    assert draft.type == ''
    vendor = Vendor.objects.create(company='Mill')
    with pytest.raises(Refused) as refused:
        _save(id=draft.pk, vendor=vendor.pk, amount='60.00')
    assert refused.value.code == 'cash_type_required'
    assert _save(id=draft.pk, vendor=vendor.pk, amount='60.00', type='cash-out').signed_available == -60
