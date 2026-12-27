"""What a synced connection sends waits for a person (Bill, 2026-12-18, Q354).

Receiving stores one bundle and writes nothing else; a replay stores nothing. A person imports it
with their own role: an order through the door. Only an active Connection asks for a status or
sends a callback.
"""
import uuid
from unittest import mock

import pytest
from rest_framework.test import APIClient

from apps.ai_assistant.models import Episode
from apps.core.models import Contact
from apps.core.models.log import Log
from apps.sync.models import Bundle, Connection
from apps.transactions.models import Order

pytestmark = pytest.mark.django_db
KEY = 'k-' + 'q' * 30


@pytest.fixture(autouse=True)
def _limits_start_at_nothing():
    """The calls a minute are counted per process: the sync tests that ran just before are not these."""
    from django.core.cache import cache
    cache.clear()


@pytest.fixture
def conn():
    c = Connection.objects.create(name='Buyer', type='api', status='active')
    c.set_sync_key(KEY)
    c.save()
    return c


def _po(**kw):
    return {'type': 'po_to_so', 'bundle_uuid': str(uuid.uuid4()),
            'sender': {'purchase_id': 41, 'purchase_ida': 'PO-41'},
            'header': {'attention': 'Receiving dock', 'terms': 'THEIR-60', 'price_level': 'A',
                       'address_full': '1 Made-up Road', 'email': 'buyer@example.com', 'phone': ''},
            'lines': [{'line_number': 1, 'item': {'item_id': 987654, 'ida': 'THEIRS-1', 'description': 'Widget'},
                       'quantity': {'active': 3}, 'price': {'unit': 4.0}}], **kw}


def _receive(payload, key=KEY, **envelope):
    response = APIClient().post('/wcapi/sync/receive/', {'payload': payload, **envelope}, format='json',
                                HTTP_X_SYNC_KEY=key)
    body = response.json()
    return response.status_code, body.get('data') or body


def _client(role, **extra):
    user = Contact.objects.create(email=f'{role}-{Contact.objects.count()}@example.com', role=role,
                                  name_first=role.title(), **extra)
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _import(client, bundle_id):
    return client.post(f'/wcapi/bundle/{bundle_id}/import/', {}, format='json')


EPISODE = {'type': 'episode', 'episodes': [{'episode_id': 'EP-q354', 'title': 'Theirs', 'narrative': 'x'}]}
FEEDBACK = {'type': 'coaching_feedback', 'feedback': [{'model': 'invoice', 'rating': 1}]}


@pytest.mark.parametrize('payload', [_po(), EPISODE, FEEDBACK], ids=['order', 'episode', 'feedback'])
def test_receiving_stores_the_bundle_and_writes_nothing_else(conn, payload):
    status, ack = _receive(payload)
    assert status == 200 and ack['ack'] is True
    bundle = Bundle.objects.get(pk=int(ack['bundle_id']))
    assert bundle.status == '' and bundle.get_payload() == payload
    assert not Order.objects.exists() and not Episode.objects.exists()
    assert not Log.objects.filter(action='coaching_feedback').exists()


def test_a_replay_without_a_key_is_stored_once_and_other_content_is_not_lost(conn):
    payload = _po()
    first, again = _receive(payload)[1], _receive(payload)[1]
    assert again['duplicate'] is True and again['bundle_id'] == first['bundle_id']
    assert Bundle.objects.count() == 1
    # Other content under a uuid already used over this Connection is not stored beside the first:
    # the sender is told, and sends it under its own uuid (bundle door review B7).
    status, told = _receive({**payload, 'header': {'attention': 'Another'}})
    assert status == 409 and told['ack'] is False and Bundle.objects.count() == 1
    _receive({**payload, 'bundle_uuid': str(uuid.uuid4()), 'header': {'attention': 'Another'}})
    assert Bundle.objects.count() == 2


def test_an_encrypted_replay_is_the_same_bundle(conn):
    from apps.sync.services.bundle_crypto import encrypt_payload
    payload = _po()
    for _ in range(2):                                    # encrypted afresh, so the envelopes differ
        APIClient().post('/wcapi/sync/receive/', {'encrypted_payload': encrypt_payload(payload, KEY)},
                         format='json', HTTP_X_SYNC_KEY=KEY)
    assert Bundle.objects.count() == 1


def test_admin_imports_an_order_once_through_the_door(conn):
    bundle_id = _receive(_po())[1]['bundle_id']
    client = _client('admin')
    with mock.patch('apps.core.services.save.save_record', wraps=__import__(
            'apps.core.services.save', fromlist=['save_record']).save_record) as door:
        response = _import(client, bundle_id)
    assert response.status_code == 200, response.content
    assert door.call_args.args[0].kind == 'user'
    order = Order.objects.get()
    [line] = order.lines.all()
    assert order.status == 'planned' and order.attention == 'Receiving dock'
    assert line.quantity['active'] == 3 and line.price['unit'] == 4.0
    assert line.item_fk_id is None and line.item['description'] == 'Widget'     # their id names nothing here
    link = order.refs['links']['bundle'][0]
    assert (link['sender_purchase_ida'], link['sender_terms'], link['sender_price_level']) == ('PO-41', 'THEIR-60', 'A')
    assert link['sender_address_full'] == '1 Made-up Road'
    assert 'THEIR-60' not in (order.terms or '')                            # terms of a sale are ours
    bundle = Bundle.objects.get()
    assert bundle.status == 'success' and bundle.config['acted_by']['verb'] == 'imported'
    again = _import(client, bundle_id)
    assert again.status_code == 409 and Order.objects.count() == 1
    # The approval releases the order as a person does at the door, so the order is first made
    # complete by the person (a received order names no customer or terms of ours).
    with mock.patch('apps.sync.views.po_so_bundle.http_requests.post'):
        early = client.post(f"/wcapi/sync/bundle/{bundle.config['bundle_uuid']}/approve/", {}, format='json')
    assert early.status_code == 409 and 'customer' in str(early.content), early.content
    from apps.orgs.models import Customer
    Order.objects.filter(pk=order.pk).update(customer_id=Customer.objects.create(company='zz Buyer').pk, terms='N30')
    with mock.patch('apps.sync.views.po_so_bundle.http_requests.post'):
        approved = client.post(f"/wcapi/sync/bundle/{bundle.config['bundle_uuid']}/approve/", {}, format='json')
    assert approved.status_code == 200, approved.content
    order.refresh_from_db()
    assert order.status == 'released'


@pytest.mark.parametrize('role', ['warehouse', 'support', 'agent', 'rep', 'customer', 'user'])
def test_other_roles_do_not_import(conn, role):
    bundle_id = _receive(_po())[1]['bundle_id']
    assert _import(_client(role, is_staff=role in ('warehouse', 'support')), bundle_id).status_code in (403, 404)
    assert not Order.objects.exists()


def test_sales_imports_only_what_its_role_may_write(conn):
    """The door decides: with no right to write an order, sales makes none."""
    from tests.test_side_doors_go_through_the_door import _grant
    bundle_id = _receive(_po())[1]['bundle_id']
    _grant('order', 'sales', {'view': ['id', 'ida', 'status'], 'edit': [], 'scope': {}})
    refused = _import(_client('sales'), bundle_id)
    assert refused.status_code == 403, refused.content
    assert not Order.objects.exists() and Bundle.objects.get().status == ''


def test_sales_does_not_import_episodes_and_admin_does(conn):
    bundle_id = _receive(EPISODE)[1]['bundle_id']
    assert _import(_client('sales'), bundle_id).status_code == 403
    response = _import(_client('admin'), bundle_id)
    assert response.status_code == 200, response.content
    assert Episode.objects.get().review_status == 'raw'


def test_a_test_bundle_is_not_imported(conn):
    bundle_id = _receive(_po(), test=True)[1]['bundle_id']
    assert _import(_client('admin'), bundle_id).status_code == 409 and not Order.objects.exists()


def test_rows_still_need_a_superuser_and_both_approvals(conn):
    # A received bundle's rows are held to its Connection's role (bundle door review B6): this one
    # may create items.
    from apps.core.models.setting import Setting
    from apps.core.services import access
    Connection.objects.filter(pk=conn.pk).update(role='sales')
    setting = Setting.objects.get(purpose='wc:model', parent_model='item')
    setting.config['access']['roles']['sales'] = {'view': ['id', 'name'], 'edit': ['name'], 'create': True, 'scope': {}}
    setting.save(update_fields=['config'])
    access.clear_cache()
    try:
        rows = {'records': [{'model_name': 'item', 'uuid': str(uuid.uuid4()), 'name': 'x'}]}
        bundle_id = _receive(rows)[1]['bundle_id']
        assert _import(_client('sales'), bundle_id).status_code == 403
        assert _import(_client('admin', is_superuser=True), bundle_id).json()['error']['code'] == 'approval_required'
    finally:
        access.clear_cache()


def test_the_console_says_what_is_waiting(conn):
    _receive(_po())
    r = _client('admin').post('/wcapi/_manage/', {'action': 'get_connection_console', 'params': {}}, format='json')
    assert r.json()['data']['results'][0]['waiting'] is True


@pytest.mark.parametrize('off', [{'status': 'paused'}, {'is_active': False}], ids=['paused', 'inactive'])
def test_status_and_callback_need_an_active_connection(conn, off):
    from apps.transactions.models import Purchase
    po = Purchase.objects.create(ida='PO-9', refs={'links': {'bundle': [{'bundle_uuid': 'b-out'}]}})
    Bundle.objects.create(connection=conn, direction='pull', config={'bundle_uuid': 'b-in'})
    Bundle.objects.create(connection=conn, direction='push', config={'bundle_uuid': 'b-out', 'purchase_id': po.pk})

    def ask():
        c = APIClient()
        return (c.get('/wcapi/sync/bundle/b-in/status/', HTTP_X_SYNC_KEY=KEY).status_code,
                c.post('/wcapi/sync/bundle/callback/', {'bundle_uuid': 'b-out', 'status': 'approved'},
                       format='json', HTTP_X_SYNC_KEY=KEY).status_code)
    Connection.objects.filter(pk=conn.pk).update(**off)
    assert ask() == (403, 403)
    po.refresh_from_db()
    assert 'status' not in po.refs['links']['bundle'][0]
    Connection.objects.filter(pk=conn.pk).update(status='active', is_active=True)
    assert ask() == (200, 200)


def test_a_key_reads_only_its_own_connections_bundles(conn):
    other = Connection.objects.create(name='Other', type='api', status='active')
    Bundle.objects.create(connection=other, direction='pull', config={'bundle_uuid': 'b-other'})
    assert APIClient().get('/wcapi/sync/bundle/b-other/status/', HTTP_X_SYNC_KEY=KEY).status_code == 404


def test_what_one_webclerk_sends_another_can_import(conn):
    """The bundle create_po_so_bundle really builds, received and imported."""
    from apps.sync.services.po_to_so_bundle import create_po_so_bundle
    from tests.test_side_doors_go_through_the_door import _purchase_and_connection
    po, vendor_conn, _ = _purchase_and_connection()
    sent = Bundle.objects.get(pk=create_po_so_bundle(po.pk, vendor_conn.pk)['bundle_id'])
    response = _import(_client('admin'), _receive(sent.get_payload())[1]['bundle_id'])
    assert response.status_code == 200, response.content
    [line] = Order.objects.get().lines.all()
    assert line.price['unit'] == 4.0 and line.quantity['active'] == 1 and line.item_fk_id is None
