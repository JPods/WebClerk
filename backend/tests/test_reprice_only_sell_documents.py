"""Only a quote, an order and an invoice are priced by customer and price level (reprice.PRICED).

Final review, finding 1: changing the customer or the price level on a work order or a purchase
that has lines ran the sell-side reprice over lines that have no price. The save stood, the answer
carried "code after hook ... failed" and a critical Action was opened to the admins for a hook
nobody had broken. One list says which documents are priced; clone, <line>~reprice and the
after-save all ask it.
"""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Action, Contact
from tests.utils import sign_in

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin():
    return sign_in(APIClient(), Contact.objects.create(email='admin@reprice.fake', role='admin', is_staff=True))


@pytest.fixture
def parties():
    from apps.orgs.models import Customer, Vendor
    return (Customer.objects.create(company='First Buyer').pk, Customer.objects.create(company='Second Buyer').pk,
            Vendor.objects.create(company='Reprice Supplier').pk)


def _document(model_key, parties):
    from apps.products.models import Item
    from apps.transactions.models import Purchase, PurchaseLine, WorkOrder, WorkOrderLine
    first, _second, vendor = parties
    item = Item.objects.create(name='Bought part', ida=f'RP-{model_key}', quantity={'on_hand': 5},
                               price={'base': 100, 'retail': 100, 'wholesale': 60})
    held = {'item_id': item.pk, 'ida_item': item.ida, 'description': item.name}
    if model_key == 'purchase':
        doc = Purchase.objects.create(vendor_id=vendor, customer_id=first, security_level=1, terms='N30')
        PurchaseLine.objects.create(purchase=doc, line_number=10, item=held, item_fk=item,
                                    quantity={'active': 4}, cost={'unit': 2.5})
    else:
        doc = WorkOrder.objects.create(customer_id=first, security_level=1)
        WorkOrderLine.objects.create(workorder=doc, line_number=10, item=held, item_fk=item,
                                     quantity={'active': 4}, cost={'unit': 2.5})
    doc.refresh_from_db()
    return doc


@pytest.mark.parametrize('model_key', ['purchase', 'workorder'])
@pytest.mark.parametrize('change', ['customer_id', 'price_level'])
def test_changing_the_party_or_price_level_of_a_document_with_no_selling_price_reprices_nothing(
        admin, parties, model_key, change):
    doc = _document(model_key, parties)
    value = parties[1] if change == 'customer_id' else 'wholesale'

    response = admin.put(f'/wcapi/{model_key}/{doc.pk}/', {change: value, 'version': doc.version}, format='json')

    assert response.status_code == 200, response.content
    doc.refresh_from_db()
    assert getattr(doc, change) == value                                    # the change was saved
    assert 'hook' not in response.content.decode()                          # and no hook failed
    assert not Action.objects.filter(refs__has_key='hook_fault').exists()   # nothing for the admins to fix
    [line] = list(doc.lines.all())
    assert line.cost['unit'] == 2.5 and not hasattr(line, 'price')                # a cost, and no selling price


def test_the_one_list_of_priced_documents_is_what_clone_and_reprice_register():
    from apps.core.services import record_clone, verbs
    from apps.transactions.services import recalc_commands, reprice
    assert reprice.PRICED == ('quote', 'order', 'invoice')
    assert not hasattr(record_clone, 'PRICED') and not hasattr(recalc_commands, 'PRICED_LINES')   # no second copy
    registered = {key for key in ('quote_line', 'order_line', 'invoice_line', 'purchase_line',
                                  'workorder_line', 'receipt_line', 'requisition_line')
                  if (key, 'reprice') in verbs.COMMANDS}
    assert registered == set(reprice.PRICED_LINES)


def test_repricing_a_line_of_a_document_that_is_not_priced_fails_loudly(parties):
    from apps.transactions.services.reprice import reprice_line
    doc = _document('workorder', parties)
    with pytest.raises(ValueError, match='no selling price'):
        reprice_line(doc.lines.get(), doc)
