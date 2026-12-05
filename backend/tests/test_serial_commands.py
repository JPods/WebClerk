"""serial~issue and serial~return are door commands on the Serial model's own lifecycle (Bill,
2026-11-29). The customer and invoice are refs.links in the standard shape; a returned unit waits,
returned, for inspection; the products routes and _manage are thin callers; there is no second path.
"""
from unittest import mock

import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.models.log import Log

pytestmark = pytest.mark.django_db


def _client(role='admin'):
    client = APIClient()
    client.force_authenticate(user=Contact.objects.create(email=f'{role}-{Contact.objects.count()}@example.com',
                                                          role=role))
    return client


@pytest.fixture
def world():
    from apps.orgs.models import Customer
    from apps.products.models import Item
    from apps.products.models.serial import Serial
    from apps.transactions.models import Invoice
    customer = Customer.objects.create(company='Serial Customer')
    invoice = Invoice.objects.create(customer_id=customer.pk, security_level=1)
    item = Item.objects.create(name='Pump')
    serial = Serial.objects.create(item_ida=item.ida or 'P', serial_ida='SN-1', status='available',
                                   security_level=1, warranty={'days': 30})
    return serial, customer, invoice


def _behaviour():
    from apps.core.services.behaviours import behaviour_for
    return type(behaviour_for('serial'))


def test_serial_issue_links_customer_and_invoice_the_standard_way_and_fires_hooks(world):
    serial, customer, invoice = world
    cls = _behaviour()
    with mock.patch.object(cls, 'before_issue', create=True) as before, \
         mock.patch.object(cls, 'after_issue', create=True) as after:
        response = _client().post(f'/wcapi/serial/{serial.pk}/issue/',
                                  {'customer_id': customer.pk, 'invoice_id': invoice.pk}, format='json')
    assert response.status_code == 200, response.content
    assert before.call_count == 1 and after.call_count == 1
    serial.refresh_from_db()
    assert serial.status == 'issued'
    assert [e['id'] for e in serial.refs['links']['customer']] == [customer.pk]
    assert [e['id'] for e in serial.refs['links']['invoice']] == [invoice.pk]
    assert 'customer_id' not in (serial.config or {}) and 'customer_id' not in serial.refs['links']
    assert Log.objects.filter(purpose='audit', record_id=serial.pk).exists()


def test_serial_return_leaves_it_returned_waiting_for_inspection(world):
    serial, customer, invoice = world
    client = _client()
    client.post(f'/wcapi/serial/{serial.pk}/issue/', {'customer_id': customer.pk, 'invoice_id': invoice.pk},
                format='json')
    with mock.patch.object(_behaviour(), 'before_return', create=True) as before:
        response = client.post(f'/wcapi/serial/{serial.pk}/return/', {'reason': 'cracked housing'}, format='json')
    assert response.status_code == 200, response.content
    assert before.call_count == 1
    assert 'inspection' in response.json()['data']['result']['waiting_for']
    serial.refresh_from_db()
    assert serial.status == 'returned'
    assert 'inspection' in str(serial.config['actions'][-1])


def test_the_products_routes_and_manage_are_thin_callers(world):
    serial, customer, invoice = world
    client = _client('warehouse')
    from tests.test_order_commands import _grant
    _grant('serial', 'warehouse', {'view': ['id', 'status'], 'edit': ['status'], 'scope': {}})
    response = client.post(f'/wcapi/products/serials/{serial.pk}/issue/', {'customer_id': customer.pk}, format='json')
    assert response.status_code == 200, response.content
    serial.refresh_from_db()
    assert serial.status == 'issued'
    response = client.post('/wcapi/_manage/', {'action': 'return_serial', 'params': {'serial_id': serial.pk}},
                           format='json')
    assert response.status_code == 200, response.content
    serial.refresh_from_db()
    assert serial.status == 'returned'


def test_a_role_that_cannot_edit_serials_does_not_issue(world):
    serial, customer, _ = world
    from tests.test_order_commands import _grant
    _grant('serial', 'production', {'view': ['id', 'status'], 'edit': [], 'scope': {}})
    response = _client('production').post(f'/wcapi/products/serials/{serial.pk}/issue/',
                                          {'customer_id': customer.pk}, format='json')
    assert response.status_code == 403


def test_the_second_path_is_gone():
    from apps.products.services.serial import serial_ops
    assert not hasattr(serial_ops, 'issue_to_sale') and not hasattr(serial_ops, 'return_from_sale')


def test_find_serials_by_customer_reads_the_standard_links(world):
    serial, customer, invoice = world
    from apps.products.services.serial.serial_lifecycle import assign_serial_on_ship, find_serials_by_customer
    assign_serial_on_ship(serial.pk, customer.pk, invoice.pk)
    assert [s['serial_id'] for s in find_serials_by_customer(customer.pk)] == [serial.pk]


def _item_with_terms(terms):
    from apps.products.models import Item
    from apps.products.models.serial import Serial
    item = Item.objects.create(name='Furniture warranty', config={'warranty': terms} if terms else {})
    return Serial.objects.create(item_id=item.pk, item_ida=item.ida or 'W', serial_ida=f'SN-W{item.pk}',
                                 status='available', security_level=1)


def test_issue_takes_the_warranty_terms_from_the_item(world):
    """Bill, 2026-12-05: WT-100 "a warranty costing $100 with a 1 year life and 6 month shelflife"."""
    _, customer, _ = world
    serial = _item_with_terms({'days': 365, 'shelf_life': {'days': 182}})
    response = _client().post(f'/wcapi/serial/{serial.pk}/issue/', {'customer_id': customer.pk}, format='json')
    assert response.status_code == 200, response.content
    serial.refresh_from_db()
    assert serial.warranty['days'] == 365 and serial.warranty['shelf_life']['days'] == 182
    assert serial.warranty['started_by'] == 'shelf_life'


def test_issue_terms_named_by_the_caller_win_and_an_item_with_none_gets_the_defaults(world):
    _, customer, _ = world
    named = _item_with_terms({'days': 365, 'shelf_life': {'days': 182}})
    response = _client().post(f'/wcapi/serial/{named.pk}/issue/',
                              {'customer_id': customer.pk, 'warranty_months': 24, 'shelf_life_days': 30}, format='json')
    assert response.status_code == 200, response.content
    named.refresh_from_db()
    assert named.warranty['days'] == 730 and named.warranty['shelf_life']['days'] == 30
    plain = _item_with_terms(None)
    assert _client().post(f'/wcapi/serial/{plain.pk}/issue/', {'customer_id': customer.pk}, format='json').status_code == 200
    plain.refresh_from_db()
    assert plain.warranty['days'] == 365 and plain.warranty['shelf_life']['days'] == 90


def test_an_item_saves_its_warranty_terms_through_the_door():
    from apps.products.models import Item
    item = Item.objects.create(name='Chair')
    response = _client().patch(f'/wcapi/item/{item.pk}/', {
        'version': item.version, 'config': {'warranty': {'days': 365, 'shelf_life': {'days': 182}}}}, format='json')
    assert response.status_code == 200, response.content
    item.refresh_from_db()
    assert item.config['warranty'] == {'days': 365, 'shelf_life': {'days': 182}}
    bad = _client().patch(f'/wcapi/item/{item.pk}/', {
        'version': item.version, 'config': {'warranty': {'days': -1}}}, format='json')
    assert bad.status_code == 400, bad.content
