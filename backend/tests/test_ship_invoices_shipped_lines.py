"""A packing invoice holds exactly the lines and quantities in its boxes (Q727).

Bill, 2026-09-23 (audit gap 4): through the one conversion engine, like any
order→invoice. No line-less invoices. The old ship step used to convert every remaining line
whatever was packed, never saved the lines the engine returns for review — so the
invoice had none — and read result keys the engine does not return.
"""
import pytest

from apps.core.services.door import Actor, Refused
from tests.conftest import OrderFactory, OrderLineFactory

pytestmark = pytest.mark.django_db


def _order_with_two_lines():
    order = OrderFactory()
    a = OrderLineFactory(order=order, line_number=1, line_type='product',
                         quantity={'active': 10, 'remaining': 10}, price={'unit': 5, 'precision': 2})
    b = OrderLineFactory(order=order, line_number=2, line_type='product',
                         quantity={'active': 4, 'remaining': 4}, price={'unit': 7, 'precision': 2})
    return order, a, b


def _pack(order, line, quantity, **more):
    from apps.transactions.services.fulfillment.fulfillment_pack import pack
    return pack(order, {'items': [{'line_id': line.pk, 'quantity': quantity}], **more}, Actor.system(source='command'))


def test_the_invoice_carries_exactly_what_was_packed():
    from apps.transactions.models import Invoice, InvoiceLine

    order, a, b = _order_with_two_lines()
    result = _pack(order, a, 6, tracking='1Z')

    invoice = Invoice.objects.get(pk=result['invoice_id'])
    lines = list(InvoiceLine.objects.filter(invoice=invoice))
    assert len(lines) == 1, "only the packed line, and never none"
    assert float(lines[0].quantity['active']) == 6
    assert lines[0].parent_line_id == a.pk

    a.refresh_from_db(), b.refresh_from_db()
    assert float(a.quantity['remaining']) == 4, "the order line keeps what was not packed"
    assert float(b.quantity['remaining']) == 4, "an unpacked line is untouched"

    order.refresh_from_db()
    assert order.shipping['packages'] == [], "a box is on one document"
    [box] = invoice.shipping['packages']
    assert box['items'][0]['quantity'] == 6 and box['tracking'] == '1Z'
    assert invoice.shipping['package_count'] == 1 and not invoice.shipping['dt_shipped'], "when it left is the shipper's to say"


def test_a_box_the_order_no_longer_covers_is_refused_before_anything_is_saved():
    """The bench refuses it first; this is an order cut while a box waited on it."""
    from apps.transactions.models import Invoice

    order, _, b = _order_with_two_lines()
    Invoice.objects.get(pk=_pack(order, b, 4)['invoice_id']).delete()
    type(b).objects.filter(pk=b.pk).update(quantity={'active': 3, 'remaining': 3})
    order.refresh_from_db()

    from apps.transactions.services.fulfillment.fulfillment_pack import pack
    with pytest.raises(Refused, match='4 to invoice from box 1 and 3 left'):
        pack(order, {'waiting': True}, Actor.system(source='command'))

    assert not Invoice.objects.exists(), "the header rolls back with the refusal"


def test_a_box_closed_through_the_door_makes_the_invoice_and_writes_what_it_declares():
    """As a person, nothing replaced: the door runs the command, so every model the invoice writes is
    one order~pack declares (tests/command_writes.py)."""
    from rest_framework.test import APIClient
    from apps.core.models import Contact
    from apps.products.models import Item
    from apps.transactions.models import Invoice, InvoiceLine
    item = Item.objects.create(name='Shipped part', ida='SHIP-1', quantity={'on_hand': 20, 'on_so': 10})
    order, a, _b = _order_with_two_lines()
    type(order).objects.filter(pk=order.pk).update(security_level=1)
    type(a).objects.filter(pk=a.pk).update(item={'item_id': item.pk, 'ida_item': item.ida}, item_fk=item)
    client = APIClient()
    client.force_authenticate(user=Contact.objects.create(email='shipper@example.com', role='admin'))

    packed = client.post(f'/wcapi/order/{order.pk}/pack/', {'items': [{'line_id': a.pk, 'quantity': 6}]},
                         format='json')

    assert packed.status_code == 200, packed.content
    invoice = Invoice.objects.get(pk=packed.json()['data']['result']['invoice_id'])
    [line] = list(InvoiceLine.objects.filter(invoice=invoice))
    assert float(line.quantity['active']) == 6 and line.parent_line_id == a.pk
