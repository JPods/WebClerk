"""The Connection Console (Bill, 2026-11-29): employees read every bundle, both directions,
pending and actioned; admin sends and approves; no Connection secret ever appears.

How secrets are kept out: the console builds each row from named facts (connection_console.row).
These tests plant a sync key, an encrypted payload, an encryption block and maps on the bundle
and its Connection, and look for each in the whole response, for an employee and for an admin.
"""
from unittest import mock

import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact

pytestmark = pytest.mark.django_db

KEY = 'k-SECRET-' + 'z' * 24
PAYLOAD_MARK = 'PAYLOAD-SECRET-MARK'
ENCRYPTION_MARK = 'ENCRYPTION-SECRET-MARK'
MAPS_MARK = 'MAPS-SECRET-MARK'


def _client(role, **extra):
    user = Contact.objects.create(email=f'{role}-{Contact.objects.count()}@example.com', role=role,
                                  name_first=role.title(), **extra)
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.fixture
def bundles():
    from apps.sync.models import Bundle, Connection
    conn = Connection.objects.create(name='Acme Supply', type='api', status='active',
                                     config={'endpoint': 'https://partner.invalid/', 'token': KEY})
    conn.set_sync_key(KEY)
    conn.save()
    sent = Bundle.objects.create(connection=conn, direction='push', model_name='purchase', status='success',
                                 config={'bundle_uuid': 'u-out', 'purchase_id': 41, 'purchase_ida': 'PO-41',
                                         'acted_by': {'id': 1, 'name': 'Ann Admin', 'verb': 'sent', 'dt': 5}},
                                 payload={'data': PAYLOAD_MARK}, encryption={'key': ENCRYPTION_MARK},
                                 maps={'m': MAPS_MARK}, response={'ack': True, 'echo_key': KEY[:4]})
    failed = Bundle.objects.create(connection=conn, direction='push', model_name='purchase', status='error',
                                   config={'bundle_uuid': 'u-bad', 'purchase_id': 42},
                                   response={'error': 'Connection refused', 'secret': KEY})
    received = Bundle.objects.create(connection=conn, direction='pull', model_name='order', status='pending',
                                     config={'bundle_uuid': 'u-in'}, response={'order_id': 7, 'order_ida': 'SO-7'})
    return sent, failed, received


def _get(client, headers=None, **params):
    response = client.post('/wcapi/_manage/', {'action': 'get_connection_console', 'params': params},
                           format='json', **(headers or {}))
    return response, (response.json().get('data') if response.status_code == 200 else None)


@pytest.mark.parametrize('role', ['admin', 'accounting', 'sales', 'production', 'warehouse', 'support'])
def test_every_employee_reads_the_console(bundles, role):
    response, data = _get(_client(role))
    assert response.status_code == 200, response.content
    assert {r['direction'] for r in data['results']} == {'push', 'pull'}
    assert data['total'] == 3


@pytest.mark.parametrize('role', ['rep', 'agent', 'customer', 'buyer', 'vendor', 'manufacturer', 'user'])
def test_rep_agent_and_portal_do_not(bundles, role):
    response, _ = _get(_client(role, is_staff=True))
    assert response.status_code == 403
    assert 'employees' in response.json()['message'] or 'staff' in response.json()['message']


def test_an_agent_acting_as_an_employee_is_still_an_agent(bundles):
    response, _ = _get(_client('agent'), headers={'HTTP_X_WC_ACT_AS': 'sales'})
    assert response.status_code == 403


def test_a_row_says_direction_partner_record_status_when_who_and_error(bundles):
    sent, failed, received = bundles
    _r, data = _get(_client('sales'))
    rows = {r['id']: r for r in data['results']}
    out = rows[sent.pk]
    assert out['partner']['name'] == 'Acme Supply' and out['record'] == {'model': 'purchase', 'purchase_id': 41,
                                                                         'purchase_ida': 'PO-41'}
    assert out['acted_by']['name'] == 'Ann Admin' and out['status'] == 'success' and out['dt_created']
    assert rows[failed.pk]['error'] == 'Connection refused'
    assert rows[received.pk]['record']['order_ida'] == 'SO-7'


def test_filters_on_direction_and_status(bundles):
    client = _client('support')
    _r, data = _get(client, direction='pull')
    assert [r['direction'] for r in data['results']] == ['pull']
    _r, data = _get(client, status='error')
    assert [r['status'] for r in data['results']] == ['error']
    assert set(data['directions']) == {'push', 'pull'} and 'error' in data['statuses']


@pytest.mark.parametrize('role', ['sales', 'admin'])
def test_no_connection_secret_appears(bundles, role):
    response, _ = _get(_client(role))
    body = response.content.decode()
    for secret in (KEY, PAYLOAD_MARK, ENCRYPTION_MARK, MAPS_MARK, 'partner.invalid', 'sync_key', 'encrypted'):
        assert secret not in body, secret


def test_only_admin_is_offered_send_and_approve(bundles):
    _r, data = _get(_client('sales'))
    assert data['may_send'] is False and data['may_approve'] is False and 'connections' not in data
    _r, data = _get(_client('admin'))
    assert data['may_send'] is True and data['connections'] == [{'id': bundles[0].connection_id, 'name': 'Acme Supply'}]


def test_a_send_records_who_sent_it():
    """The console's who-acted column comes from the send itself."""
    from apps.sync.models import Bundle
    from tests.test_side_doors_go_through_the_door import _ack, _purchase_and_connection
    po, conn, _ = _purchase_and_connection()
    client = _client('admin')
    with mock.patch('apps.sync.views.po_so_bundle.http_requests.post', return_value=_ack()):
        response = client.post(f'/wcapi/sync/po-to-so/{po.pk}/', {'connection_id': conn.pk}, format='json')
    assert response.status_code == 201, response.content
    bundle = Bundle.objects.get(pk=response.json()['data']['bundle_id'])
    assert bundle.config['acted_by']['verb'] == 'sent' and bundle.config['acted_by']['name'] == 'Admin'
