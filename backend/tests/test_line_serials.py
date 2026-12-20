"""A serialized item's line: its quantity is the count of its serial numbers (Bill, 2026-12-05,
of WC2: the quantity "was limited to the count of selected serial records", on invoices and
receipts)."""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact

pytestmark = pytest.mark.django_db


def _client(role='admin'):
    client = APIClient()
    client.force_authenticate(user=Contact.objects.create(email=f'{role}-{Contact.objects.count()}@example.com',
                                                          role=role))
    return client


@pytest.fixture
def world():
    from apps.orgs.models import Customer, Vendor
    from apps.products.models import Item
    from apps.products.models.serial import Serial
    customer = Customer.objects.create(company='Serial Customer', security_level=1)
    vendor = Vendor.objects.create(company='Pump Supply', security_level=1)
    from apps.products.models import Warehouse
    Warehouse.objects.create(code='WH1', name='Main')   # the default warehouse stock lands in
    item = Item.objects.create(name='Pump', ida='PMP-1', security_level=1,
                               config={'warranty': {'days': 365, 'shelf_life': {'days': 182}}})
    item.is_serialized = True
    item.save()
    units = [Serial.objects.create(item_id=item.pk, item_ida=item.ida, serial_ida=f'SN-{n}', status='available',
                                   security_level=1) for n in (1, 2, 3)]
    return customer, vendor, item, units


def _document(client, model, body, item, qty=0, **line):
    made = client.post(f'/wcapi/{model}/', {}, format='json').json()['data']
    saved = client.put(f'/wcapi/{model}/{made["id"]}/', {
        **body, 'version': made['record']['version'],
        'lines': [{'item': {'item_id': item.pk}, 'quantity': {'active': qty}, **line}]}, format='json')
    assert saved.status_code == 200, saved.content
    return made['id'], saved


def _line(model, doc_id):
    from django.apps import apps
    name = {'invoice': 'InvoiceLine', 'receipt': 'ReceiptLine'}[model]
    return apps.get_model('transactions', name).objects.get(**{f'{model}_id': doc_id})


def test_choosing_units_on_an_invoice_line_issues_them_and_sets_the_quantity(world):
    customer, _vendor, item, units = world
    client = _client()
    invoice_id, _ = _document(client, 'invoice', {'customer_id': customer.pk}, item)
    line = _line('invoice', invoice_id)
    r = client.post(f'/wcapi/invoice_line/{line.pk}/serials/', {'serial_ids': [units[0].pk, units[1].pk]}, format='json')
    assert r.status_code == 200, r.content
    line.refresh_from_db()
    assert line.quantity['active'] == 2
    for unit in units[:2]:
        unit.refresh_from_db()
        assert unit.status == 'issued' and unit.config['sales_line_ref'] == line.pk
        assert unit.warranty['days'] == 365 and unit.warranty['shelf_life']['days'] == 182
    # Taking one off puts it back in stock and the quantity follows.
    r = client.post(f'/wcapi/invoice_line/{line.pk}/serials/', {'serial_ids': [units[1].pk]}, format='json')
    assert r.status_code == 200, r.content
    line.refresh_from_db(); units[0].refresh_from_db()
    assert line.quantity['active'] == 1 and units[0].status == 'available'
    assert 'SN-2' in str(r.content) and 'SN-1' not in str(r.content), r.content


def test_a_typed_quantity_on_a_serialized_line_is_refused_and_told_the_command(world):
    customer, _vendor, item, units = world
    client = _client()
    invoice_id, _ = _document(client, 'invoice', {'customer_id': customer.pk}, item)
    line = _line('invoice', invoice_id)
    from apps.transactions.models import Invoice
    invoice = Invoice.objects.get(pk=invoice_id)
    r = client.put(f'/wcapi/invoice/{invoice_id}/', {'version': invoice.version, 'lines': [
        {'id': line.pk, 'version': line.version, '_dirty': True, 'quantity': {'active': 2}}]}, format='json')
    assert r.status_code == 409 and 'quantity_is_serial_count' in str(r.content), r.content
    line.refresh_from_db()
    assert line.quantity['active'] == 0


def test_a_unit_not_in_stock_or_of_another_item_is_refused(world):
    customer, _vendor, item, units = world
    from apps.products.models.serial import Serial
    client = _client()
    invoice_id, _ = _document(client, 'invoice', {'customer_id': customer.pk}, item)
    line = _line('invoice', invoice_id)
    Serial.objects.filter(pk=units[2].pk).update(status='returned')
    r = client.post(f'/wcapi/invoice_line/{line.pk}/serials/', {'serial_ids': [units[2].pk]}, format='json')
    assert r.status_code == 409 and 'not_in_stock' in str(r.content), r.content
    other = Serial.objects.create(item_id=item.pk + 999, item_ida='OTHER', serial_ida='SN-X', status='available', security_level=1)
    r = client.post(f'/wcapi/invoice_line/{line.pk}/serials/', {'serial_ids': [other.pk]}, format='json')
    assert r.status_code == 409 and 'not_this_item' in str(r.content), r.content


def test_a_new_line_with_a_quantity_is_saved_with_a_note_not_refused(world):
    customer, _vendor, item, _units = world
    _id, saved = _document(_client(), 'invoice', {'customer_id': customer.pk}, item, qty=2)
    assert 'serial number' in str(saved.content)


def test_serial_numbers_typed_on_a_receipt_line_become_units_in_stock(world):
    _customer, vendor, item, _units = world
    from apps.products.models.serial import Serial
    client = _client()
    from apps.products.models import Warehouse
    here = Warehouse.objects.get(code='WH1')
    receipt_id, _ = _document(client, 'receipt', {'vendor_id': vendor.pk}, item, warehouse=here.pk)
    line = _line('receipt', receipt_id)
    type(line).objects.filter(pk=line.pk).update(warehouse_id=None)      # one saved before it was asked for
    # With no warehouse the line has nowhere to land stock: refused in words, nothing kept.
    r = client.post(f'/wcapi/receipt_line/{line.pk}/serials/', {'serial_idas': ['R-1']}, format='json')
    assert r.status_code == 409 and 'line_not_ready' in str(r.content), r.content
    assert not Serial.objects.filter(serial_ida='R-1').exists()
    type(line).objects.filter(pk=line.pk).update(warehouse_id=here.pk)
    r = client.post(f'/wcapi/receipt_line/{line.pk}/serials/', {'serial_idas': ['R-1', 'R-2']}, format='json')
    assert r.status_code == 200, r.content
    line.refresh_from_db()
    assert line.quantity['active'] == 2
    made = Serial.objects.filter(refs__source__receipt_line_id=line.pk)
    assert sorted(made.values_list('serial_ida', 'status')) == [('R-1', 'received'), ('R-2', 'received')]
    r = client.post(f'/wcapi/receipt_line/{line.pk}/serials/', {'serial_idas': ['R-2']}, format='json')
    assert r.status_code == 200, r.content
    line.refresh_from_db()
    assert line.quantity['active'] == 1 and not Serial.objects.filter(serial_ida='R-1').exists()


def test_a_line_of_an_item_that_is_not_serialized_types_its_quantity(world):
    customer, _vendor, _item, _units = world
    from apps.products.models import Item
    plain = Item.objects.create(name='Bolt', ida='BLT-1', security_level=1)
    client = _client()
    invoice_id, _ = _document(client, 'invoice', {'customer_id': customer.pk}, plain, qty=3)
    line = _line('invoice', invoice_id)
    assert line.quantity['active'] == 3
    r = client.post(f'/wcapi/invoice_line/{line.pk}/serials/', {'serial_ids': []}, format='json')
    assert r.status_code == 409 and 'not_serialized' in str(r.content), r.content
