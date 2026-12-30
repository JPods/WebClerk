"""Bill, 2026-12-29: "Unjournalized transations can be canceled, returning acted on items back to their original inventory and other
transaction states." A serialized item's units are such a state (review of merged12, M1): a receipt that ends leaves no unit of its own
behind, and an invoice that ends puts the units it shipped back in stock, with nobody's name and no warranty running. Bill ruled it
so (Q860, 2026-12-29); the behaviour is line_serials.give_up, stuck and held_again."""
import pytest

from apps.products.models import InventoryLayer, Item
from apps.products.models.serial import Serial
from apps.transactions.models import Invoice, Receipt
from apps.transactions.services import line_serials
from tests.test_line_serials import _client, _document, _line, world  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures('chart_of_accounts')]


def _on_hand(item):
    return sum(float(layer.remaining_qty()) for layer in InventoryLayer.objects.filter(item=item))


def _received(client, vendor, item, numbers=('R-1', 'R-2')):
    """A receipt, not journalized, whose one line received these serial numbers."""
    from apps.products.models import Warehouse
    receipt_id, _ = _document(client, 'receipt', {'vendor_id': vendor.pk}, item, warehouse=Warehouse.objects.get(code='WH1').pk)
    line = _line('receipt', receipt_id)
    r = client.post(f'/wcapi/receipt_line/{line.pk}/serials/', {'serial_idas': list(numbers)}, format='json')
    assert r.status_code == 200, r.content
    return Receipt.objects.get(pk=receipt_id), line


def _shipped(client, customer, item, units):
    """An invoice, not journalized, whose one line ships these units."""
    invoice_id, _ = _document(client, 'invoice', {'customer_id': customer.pk}, item)
    line = _line('invoice', invoice_id)
    r = client.post(f'/wcapi/invoice_line/{line.pk}/serials/', {'serial_ids': [u.pk for u in units]}, format='json')
    assert r.status_code == 200, r.content
    return Invoice.objects.get(pk=invoice_id), line


def _end(client, document, how):
    kind = document._meta.model_name
    document.refresh_from_db()
    if how == 'delete':
        return client.delete(f'/wcapi/{kind}/{document.pk}/')
    return client.put(f'/wcapi/{kind}/{document.pk}/', {'version': document.version, 'status': how}, format='json')


def _offered(item):
    return [unit['serial_ida'] for unit in line_serials.in_stock(item.pk)]


@pytest.mark.parametrize('how', ['canceled', 'delete'])
def test_a_receipt_of_two_serialized_units_that_ends_leaves_no_unit_behind(world, how):  # noqa: F811
    """2 received: 2 on hand, 2 units. Canceled or deleted: 0 on hand, and no unit of it is offered to an invoice line."""
    _customer, vendor, item, _units = world
    client = _client()
    receipt, line = _received(client, vendor, item)
    assert _on_hand(item) == 2 and _offered(item) == ['R-1', 'R-2', 'SN-1', 'SN-2', 'SN-3']
    r = _end(client, receipt, how)
    assert r.status_code == 200, r.content
    assert _on_hand(item) == 0
    assert not Serial.objects.filter(serial_ida__in=['R-1', 'R-2']).exists()
    assert _offered(item) == ['SN-1', 'SN-2', 'SN-3']


def test_a_voided_invoice_puts_its_unit_back_in_stock_with_no_customer_and_no_warranty(world):  # noqa: F811
    """1 of 2 received units shipped: issued to the customer, its warranty dated. Voided: available, nobody's, no dates, and the next
    invoice can choose it."""
    customer, vendor, item, _units = world
    client = _client()
    _received(client, vendor, item)
    unit = Serial.objects.get(serial_ida='R-1')
    invoice, line = _shipped(client, customer, item, [unit])
    unit.refresh_from_db()
    assert unit.status == 'issued' and unit.sale_link_id('customer') == customer.pk and unit.warranty['dt_end']
    assert _on_hand(item) == 1 and 'R-1' not in _offered(item)
    r = _end(client, invoice, 'void')
    assert r.status_code == 200, r.content
    unit.refresh_from_db()
    assert unit.status == 'available' and unit.config['sales_line_ref'] is None and unit.config['dt_shipped'] is None
    assert unit.sale_link_id('customer') is None and unit.sale_link_id('invoice') is None
    assert unit.warranty['dt_start'] is None and unit.warranty['dt_end'] is None and 'started_by' not in unit.warranty
    assert unit.warranty['days'] == 365 and unit.warranty['shelf_life'] == {'days': 182}       # the terms stay; no clock runs
    assert _on_hand(item) == 2 and 'R-1' in _offered(item)
    _again, _ = _shipped(client, customer, item, [unit])                                         # the re-invoice chooses it
    unit.refresh_from_db()
    assert unit.status == 'issued'


def test_a_deleted_invoice_puts_its_unit_back_in_stock(world):  # noqa: F811
    customer, vendor, item, _units = world
    client = _client()
    _received(client, vendor, item)
    unit = Serial.objects.get(serial_ida='R-2')
    invoice, _line_ = _shipped(client, customer, item, [unit])
    r = _end(client, invoice, 'delete')
    assert r.status_code == 200, r.content
    unit.refresh_from_db()
    assert unit.status == 'available' and unit.sale_link_id('invoice') is None and unit.warranty['dt_end'] is None
    assert _on_hand(item) == 2


@pytest.mark.parametrize('how', ['canceled', 'delete'])
def test_a_receipt_whose_unit_was_sold_on_an_invoice_is_not_ended_and_names_the_unit(world, how):  # noqa: F811
    """R-1 of the receipt is on an invoice. The receipt is refused, naming R-1, and nothing of it changes: R-2 is still its unit."""
    customer, vendor, item, _units = world
    client = _client()
    receipt, line = _received(client, vendor, item)
    _shipped(client, customer, item, [Serial.objects.get(serial_ida='R-1')])
    r = _end(client, receipt, how)
    assert r.status_code == 409 and 'cannot_go_back' in str(r.content), r.content
    said = str(r.content)
    assert 'R-1 (issued)' in said and 'R-2' not in said and 'Keep this receipt' in said, said
    receipt.refresh_from_db(); line.refresh_from_db()
    assert receipt.status != 'canceled' and line.quantity['active'] == 2
    assert sorted(Serial.objects.filter(refs__source__receipt_line_id=line.pk).values_list('serial_ida', 'status')) == [
        ('R-1', 'issued'), ('R-2', 'received')]


def test_set_back_a_serialized_line_holds_the_units_it_has_which_is_none(world):  # noqa: F811
    """Its quantity is the count of its serial numbers. A receipt canceled and set back has none, so 0 received and 0 on hand, until a
    person names them again; an invoice voided and set back ships none, and its unit stays in stock."""
    customer, vendor, item, _units = world
    client = _client()
    receipt, line = _received(client, vendor, item)
    assert _end(client, receipt, 'canceled').status_code == 200
    r = _end(client, receipt, 'released')
    assert r.status_code == 200, r.content
    line.refresh_from_db()
    assert line.quantity['active'] == 0 and 'cancel' not in line.quantity and _on_hand(item) == 0
    r = client.post(f'/wcapi/receipt_line/{line.pk}/serials/', {'serial_idas': ['R-1', 'R-2']}, format='json')
    assert r.status_code == 200, r.content
    line.refresh_from_db()
    assert line.quantity['active'] == 2 and _on_hand(item) == 2
    unit = Serial.objects.get(serial_ida='R-1')
    invoice, sold = _shipped(client, customer, item, [unit])
    assert _end(client, invoice, 'void').status_code == 200
    r = _end(client, invoice, 'planned')
    assert r.status_code == 200, r.content
    sold.refresh_from_db(); unit.refresh_from_db()
    assert sold.quantity['active'] == 0 and unit.status == 'available' and _on_hand(item) == 2


def test_a_line_of_an_item_with_no_serial_numbers_takes_its_quantity_again(world):  # noqa: F811
    """What set-back did before, it still does for an item that is not serialized."""
    customer, _vendor, _item, _units = world
    plain = Item.objects.create(name='Bolt', ida='BLT-1', security_level=1, flags={'not_tracked': True})
    client = _client()
    invoice_id, _ = _document(client, 'invoice', {'customer_id': customer.pk}, plain, qty=3)
    invoice, line = Invoice.objects.get(pk=invoice_id), _line('invoice', invoice_id)
    assert _end(client, invoice, 'void').status_code == 200
    line.refresh_from_db()
    assert (line.quantity['active'], line.quantity['cancel']) == (0, 3)
    r = _end(client, invoice, 'planned')
    assert r.status_code == 200, r.content
    line.refresh_from_db()
    assert line.quantity['active'] == 3


def test_a_unit_back_in_stock_after_a_voided_sale_goes_with_its_receipt(world):  # noqa: F811
    """A unit an invoice shipped and then gave up (the invoice was voided) is as the receipt left it: that sale did not
    happen, so the canceled receipt takes it (line_serials.never_left; browser walk 2026-12-30, defect 24, by Q860:
    "canceled receipt: serial units gone"). This test held the rule before it: such a unit read 'available', not
    'received', and the receipt stayed. A unit that was really sold and came back another way still keeps its receipt
    (tests/test_a_receipt_ends_after_its_unit_was_sold_and_came_back.py)."""
    customer, vendor, item, _units = world
    client = _client()
    receipt, line = _received(client, vendor, item)
    invoice, _sold = _shipped(client, customer, item, [Serial.objects.get(serial_ida='R-1')])
    assert _end(client, invoice, 'void').status_code == 200
    r = _end(client, receipt, 'canceled')
    assert r.status_code == 200, r.content
    assert Serial.objects.filter(refs__source__receipt_line_id=line.pk).count() == 0 and _on_hand(item) == 0
