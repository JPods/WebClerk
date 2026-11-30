"""vendor~to_purchase: a planned purchase made through the door as the person acting (family 5)."""
from unittest import mock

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
    vendor = Vendor.objects.create(company='Supply Co', security_level=1)
    item = Item.objects.create(name='Bolt', ida='B-1', quantity={'on_hand': 0, 'on_po': 0})
    return vendor, item


def test_a_purchase_is_made_through_the_door_with_hooks_and_the_log(world):
    from apps.core.services.behaviours import behaviour_for
    from apps.transactions.models import Purchase
    vendor, item = world
    cls = type(behaviour_for('vendor'))
    with mock.patch.object(cls, 'before_to_purchase', create=True) as before, \
         mock.patch.object(cls, 'after_to_purchase', create=True) as after:
        response = _client().post(f'/wcapi/vendor/{vendor.pk}/to_purchase/',
                                  {'items': [{'item_id': item.pk, 'qty': 4, 'unit_cost': 2.5}]}, format='json')
    assert response.status_code == 200, response.content
    assert before.call_count == 1 and after.call_count == 1
    p = Purchase.objects.get(pk=response.json()['data']['result']['purchase_id'])
    assert p.vendor_id == vendor.pk and p.status == 'planned' and p.refs['source']['type'] == 'suggest_purchase'
    [line] = list(p.lines.all())
    assert line.quantity['active'] == 4 and line.cost['unit'] == 2.5
    item.refresh_from_db()
    assert item.quantity['on_po'] == 4                                     # the line commits, as a person's would
    assert Log.objects.filter(purpose='audit', model_name__iexact='purchase', record_id=p.pk).exists()


def test_a_bad_entry_is_refused_by_name_and_nothing_is_made(world):
    from apps.transactions.models import Purchase
    vendor, item = world
    before = Purchase.objects.count()
    response = _client().post(f'/wcapi/vendor/{vendor.pk}/to_purchase/',
                              {'items': [{'item_id': item.pk, 'qty': 2}, {'item_id': 999999, 'qty': 1},
                                         {'item_id': item.pk, 'qty': 0}]}, format='json')
    assert response.status_code == 400 and 'purchase_items_refused' in str(response.content)
    assert '#2 (no such item)' in response.json()['message'] and '#3 (qty must be above 0)' in response.json()['message']
    assert Purchase.objects.count() == before


def test_without_the_create_right_on_purchase_nothing_is_made(world):
    from tests.test_order_commands import _grant
    from apps.transactions.models import Purchase
    vendor, item = world
    _grant('vendor', 'warehouse', {'view': ['id', 'company'], 'edit': [], 'scope': {}})
    _grant('purchase', 'warehouse', {'view': ['id', 'status'], 'edit': ['status'], 'scope': {}, 'create': False})
    before = Purchase.objects.count()
    response = _client('warehouse').post(f'/wcapi/vendor/{vendor.pk}/to_purchase/',
                                         {'items': [{'item_id': item.pk, 'qty': 1}]}, format='json')
    assert response.status_code == 403 and 'create_not_permitted' in str(response.content)
    assert Purchase.objects.count() == before


def test_manage_create_draft_purchase_is_a_thin_caller(world):
    vendor, item = world
    response = _client().post('/wcapi/_manage/', {'action': 'create_draft_purchase', 'params': {
        'vendor_id': vendor.pk, 'items': [{'item_id': item.pk, 'qty': 1, 'unit_cost': 1}]}}, format='json')
    assert response.status_code == 200, response.content
