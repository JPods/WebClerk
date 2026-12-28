"""What a partner says of our purchase is checked and saved through the door (L7c-002), and asking a
partner is a POST, since it changes the purchase (L7c-007). No partner is reached: the call is mocked."""
from unittest import mock

import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.sync.models import Bundle, Connection
from apps.transactions.models import Purchase
from tests.utils import sign_in

pytestmark = pytest.mark.django_db
KEY = 'k-' + 'x' * 30
GOOD = {'order_id': 88, 'order_ida': 'SO-88', 'status': 'approved', 'dt_approved': 1700000000000}


@pytest.fixture
def sent():
    conn = Connection.objects.create(name='Partner', type='api', status='active', role='vendor',
                                     config={'endpoint': 'https://partner.invalid/wcapi/sync/receive/'})
    conn.set_sync_key(KEY)
    conn.save()
    po = Purchase.objects.create(ida='PO-9', refs={'links': {'bundle': [
        {'bundle_uuid': 'b-out', 'status': 'queued'}, {'bundle_uuid': 'b-other', 'status': 'queued'}]}})
    Bundle.objects.create(connection=conn, direction='push', config={'bundle_uuid': 'b-out', 'purchase_id': po.pk})
    return po


def _callback(**body):
    return APIClient().post('/wcapi/sync/bundle/callback/', {'bundle_uuid': 'b-out', **body}, format='json',
                            HTTP_X_SYNC_KEY=KEY)


def _entries(po):
    po.refresh_from_db()
    return po.refs['links']['bundle']


def test_a_callback_is_a_door_save_of_its_own_entry(sent, monkeypatch):
    from apps.core.services import save
    seen, real = [], save.save_record
    monkeypatch.setattr(save, 'save_record', lambda actor, data, **k: (seen.append((actor.kind, actor.source, k['model_key'])),
                                                                       real(actor, data, **k))[1])
    assert _callback(**GOOD).status_code == 200
    mine, other = _entries(sent)
    assert mine == {'bundle_uuid': 'b-out', 'status': 'approved', 'remote_order_id': 88, 'remote_order_ida': 'SO-88',
                    'dt_approved': 1700000000000}
    assert other == {'bundle_uuid': 'b-other', 'status': 'queued'}
    assert ('system', 'partner_status', 'purchase') in seen


@pytest.mark.parametrize('wrong', [{'status': {'a': 1}}, {'status': None}, {'order_id': 'DROP'}, {'order_ida': ['x']},
                                   {'dt_approved': 'soon'}, {'status': 'x' * 500}])
def test_a_wrong_value_is_refused_and_nothing_is_kept(sent, wrong):
    before = _entries(sent)
    response = _callback(**{**GOOD, **wrong})
    assert response.status_code == 400 and next(iter(wrong)) in str(response.content), response.content
    assert _entries(sent) == before


def test_asking_a_partner_is_a_post(sent):
    admin = sign_in(APIClient(), Contact.objects.create(email='ada@example.test', role='admin'))
    url = f'/wcapi/sync/po-status/{sent.pk}/b-out/'
    answer = mock.Mock(status_code=200, headers={'content-type': 'application/json'})
    answer.json.return_value = {'bundle_uuid': 'b-out', **GOOD}
    with mock.patch('apps.sync.services.po_status_poll.http_requests.get', return_value=answer) as asked:
        assert admin.get(url).status_code == 405
        assert not asked.called and _entries(sent)[0]['status'] == 'queued'
        assert admin.post(url, {}, format='json').status_code == 200
    assert _entries(sent)[0]['remote_order_id'] == 88
