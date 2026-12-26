"""Approving a received order releases that order and no other (bundle door review B7).

The sender chooses a bundle's uuid. Over one Connection a uuid is used once; where two received
bundles carry one uuid all the same, the approval says which by the bundle's id.
"""
import uuid
from unittest import mock

import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.sync.models import Bundle, Connection
from apps.transactions.models import Order

pytestmark = pytest.mark.django_db
KEYS = ('k-' + 'a' * 30, 'k-' + 'b' * 30)


def _conn(n):
    c = Connection.objects.create(name=f'Buyer {n}', type='api', status='active')
    c.set_sync_key(KEYS[n])
    c.save()
    return c


def _po(bundle_uuid, attention):
    return {'type': 'po_to_so', 'bundle_uuid': bundle_uuid, 'sender': {'purchase_id': 41, 'purchase_ida': 'PO-41'},
            'header': {'attention': attention},
            'lines': [{'line_number': 1, 'item': {'ida': 'THEIRS-1', 'description': 'Widget'},
                       'quantity': {'active': 3}, 'price': {'unit': 4.0}}]}


def _receive(payload, key):
    r = APIClient().post('/wcapi/sync/receive/', {'payload': payload}, format='json', HTTP_X_SYNC_KEY=key)
    body = r.json()
    return r.status_code, body.get('data') or body, body


def _admin():
    client = APIClient()
    client.force_authenticate(user=Contact.objects.create(email=f'admin-{Contact.objects.count()}@example.com', role='admin'))
    return client


def _approve(client, bundle_uuid, **body):
    with mock.patch('apps.sync.views.po_so_bundle.http_requests.post'):
        return client.post(f'/wcapi/sync/bundle/{bundle_uuid}/approve/', body, format='json')


def test_a_uuid_is_used_once_over_a_connection():
    _conn(0)
    shared = str(uuid.uuid4())
    assert _receive(_po(shared, 'First'), KEYS[0])[0] == 200
    status, data, body = _receive(_po(shared, 'Corrected'), KEYS[0])
    assert status == 409 and data['ack'] is False and 'new bundle_uuid' in str(body)
    assert Bundle.objects.count() == 1
    assert _receive(_po(shared, 'First'), KEYS[0])[1]['duplicate'] is True          # the same content is a replay


def test_the_approval_names_its_bundle_when_two_carry_one_uuid():
    _conn(0), _conn(1)
    shared = str(uuid.uuid4())
    admin = _admin()
    ids = [int(_receive(_po(shared, f'Buyer {n}'), KEYS[n])[1]['bundle_id']) for n in (0, 1)]
    for bundle_id in ids:
        assert admin.post(f'/wcapi/bundle/{bundle_id}/import/', {}, format='json').status_code == 200
    first, second = (Order.objects.get(pk=Bundle.objects.get(pk=i).response['order_id']) for i in ids)

    unsaid = _approve(admin, shared)
    assert unsaid.status_code == 409 and unsaid.json()['error']['code'] == 'which_bundle', unsaid.content
    first.refresh_from_db(), second.refresh_from_db()
    assert (first.status, second.status) == ('planned', 'planned')

    assert _approve(admin, shared, bundle_id=ids[1]).status_code == 200
    first.refresh_from_db(), second.refresh_from_db()
    assert (first.status, second.status) == ('planned', 'released'), 'the one named, and not the first found'
    assert first.refs['links']['bundle'][0]['status'] == 'pending-approval'
    assert Bundle.objects.get(pk=ids[1]).config['acted_by']['verb'] == 'approved'
    assert Bundle.objects.get(pk=ids[0]).config['acted_by']['verb'] == 'imported'


def test_an_id_that_is_not_that_uuids_bundle_approves_nothing():
    _conn(0)
    admin = _admin()
    one, other = str(uuid.uuid4()), str(uuid.uuid4())
    ids = [int(_receive(_po(u, 'x'), KEYS[0])[1]['bundle_id']) for u in (one, other)]
    for bundle_id in ids:
        admin.post(f'/wcapi/bundle/{bundle_id}/import/', {}, format='json')
    assert _approve(admin, one, bundle_id=ids[1]).status_code == 400
    assert not Order.objects.filter(status='released').exists()
