"""Receiving a serial: one path, `new` under its item and its purchase, then serial~receive
(the lead, 2026-11-30; family 7 B)."""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.models.log import Log

pytestmark = pytest.mark.django_db


def _client(role='admin'):
    user = Contact.objects.create(email=f'{role}-{Contact.objects.count()}@example.com', role=role)
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.fixture
def world():
    from apps.orgs.models import Vendor
    from apps.products.models import Item
    from apps.transactions.models import Purchase
    vendor = Vendor.objects.create(company='Pump Supply', security_level=1)
    item = Item.objects.create(name='Pump', ida='PMP-1', security_level=1)
    purchase = Purchase.objects.create(vendor_id=vendor.pk, status='released', terms='N30', security_level=1)
    return vendor, item, purchase


def _links(serial, bucket):
    return [e['id'] for e in ((serial.refs or {}).get('links') or {}).get(bucket) or []]


def test_received_on_a_purchase_the_serial_carries_its_item_purchase_and_vendor(world):
    from apps.products.models import Serial
    vendor, item, purchase = world
    r = _client().post('/wcapi/_manage/', {'action': 'create_serial_on_receive', 'params': {
        'item_id': item.pk, 'serial_number': 'SN-1', 'purchase_id': purchase.pk, 'purchase_line_id': 55,
        'unit_cost': 120}}, format='json')
    assert r.status_code == 200, r.content
    s = Serial.objects.get(serial_ida='SN-1')
    assert (s.item_id, s.item_ida, s.status) == (item.pk, 'PMP-1', 'received')
    assert _links(s, 'purchase') == [purchase.pk] and _links(s, 'vendor') == [vendor.pk]
    assert s.refs['source']['purchase_line_id'] == 55 and s.config['cost'] == 120
    assert not {'vendor_id', 'purchase_id', 'purchase_line_ref'} & set(s.config)
    assert s.config['actions'][-1]['action'] == 'Received on purchase order'
    entry = Log.objects.filter(purpose='audit', model_name__iexact='serial', record_id=s.pk).order_by('pk').first()
    assert entry is not None and entry.user_id == Contact.objects.order_by('-pk').first().pk   # the person


def test_the_rest_receive_view_is_the_same_path(world):
    from apps.products.models import Serial
    vendor, item, _p = world
    r = _client().post(f'/wcapi/products/items/{item.pk}/serials/receive/', {'serial_number': 'SN-2', 'vendor_id': vendor.pk},
                       format='json')
    assert r.status_code == 201, r.content
    s = Serial.objects.get(serial_ida='SN-2')
    assert _links(s, 'vendor') == [vendor.pk] and s.status == 'received'


def test_a_serial_number_already_on_the_item_is_refused_by_name(world):
    from apps.products.services.serial.serial_receive import receive_unit
    from apps.core.services.door import Actor, Refused
    _v, item, _p = world
    actor = Actor(user=Contact.objects.create(email='dup@example.com', role='admin'), kind='user')
    receive_unit(actor, item.pk, 'SN-3')
    with pytest.raises(Refused) as e:
        receive_unit(actor, item.pk, 'SN-3')
    assert e.value.code == 'serial_exists' and 'SN-3' in e.value.message


def test_a_parent_the_caller_cannot_read_makes_nothing(world):
    from tests.test_order_commands import _grant
    from apps.products.models import Serial
    _v, item, purchase = world
    _grant('serial', 'warehouse', {'view': ['@all'], 'edit': ['@all'], 'scope': {}, 'create': True})
    _grant('item', 'warehouse', {'view': ['id', 'name'], 'edit': [], 'scope': {}})
    _grant('purchase', 'warehouse', {'view': ['id', 'status'], 'edit': [], 'scope': {'id': -1}})
    from apps.products.services.serial.serial_receive import receive_unit
    from apps.core.services.door import Actor, Refused
    actor = Actor(user=Contact.objects.create(email='wh@example.com', role='warehouse'), kind='user')
    with pytest.raises(Refused) as e:
        receive_unit(actor, item.pk, 'SN-4', purchase_id=purchase.pk)
    assert e.value.code == 'parent_not_found'
    assert not Serial.objects.filter(serial_ida='SN-4').exists()


def test_a_received_serial_is_not_received_again(world):
    from apps.products.models import Serial
    from apps.products.services.serial.serial_receive import receive_unit
    from apps.core.services.door import Actor
    _v, item, _p = world
    actor = Actor(user=Contact.objects.create(email='twice@example.com', role='admin'), kind='user')
    receive_unit(actor, item.pk, 'SN-5')
    s = Serial.objects.get(serial_ida='SN-5')
    r = _client().post(f'/wcapi/serial/{s.pk}/receive/', {}, format='json')
    assert r.status_code == 409 and 'already_received' in str(r.content)


def test_the_bulk_load_receives_through_the_same_path(world):
    from apps.products.models import Serial
    from apps.products.services.serial.serial_bulk import bulk_receive_serials
    from apps.core.services.door import Actor
    vendor, item, purchase = world
    actor = Actor(user=Contact.objects.create(email='bulk@example.com', role='admin'), kind='user')
    out = bulk_receive_serials(actor, {'item_ida': 'PMP-1', 'count': 2, 'purchase_id': purchase.pk,
                                       'serials': [{'serial_ida': 'B-1'}, {'serial_ida': 'B-2', 'cost': 9}]})
    assert out['errors'] == [] and out['count'] == 2
    for s in Serial.objects.filter(serial_ida__in=['B-1', 'B-2']):
        assert s.status == 'received' and _links(s, 'purchase') == [purchase.pk] and _links(s, 'vendor') == [vendor.pk]


def test_search_by_vendor_reads_the_standard_link(world):
    from apps.products.services.serial.serial_ops import search_by_vendor
    from apps.products.services.serial.serial_receive import receive_unit
    from apps.core.services.door import Actor
    vendor, item, _p = world
    actor = Actor(user=Contact.objects.create(email='sv@example.com', role='admin'), kind='user')
    receive_unit(actor, item.pk, 'SN-6', vendor_id=vendor.pk)
    assert [s.serial_ida for s in search_by_vendor(vendor.pk)] == ['SN-6']
