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


def _made_complete(*orders):
    """What sales adds to a received order before it can be released: our customer and our terms."""
    from apps.orgs.models import Customer
    customer = Customer.objects.create(company='zz Buyer')
    Order.objects.filter(pk__in=[o.pk for o in orders]).update(customer_id=customer.pk, terms='N30')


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
    _made_complete(first, second)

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


def _one_received_order(admin):
    _conn(0)
    one = str(uuid.uuid4())
    bundle_id = int(_receive(_po(one, 'x'), KEYS[0])[1]['bundle_id'])
    assert admin.post(f'/wcapi/bundle/{bundle_id}/import/', {}, format='json').status_code == 200
    bundle = Bundle.objects.get(pk=bundle_id)
    _made_complete(Order.objects.get(pk=bundle.response['order_id']))
    return one, bundle


def test_the_approval_releases_the_order_through_the_door_as_the_approver():
    """Not by a write beside the door: the same save of status a person makes, as that person."""
    from apps.core.services import save
    admin = _admin()
    one, bundle = _one_received_order(admin)
    with mock.patch.object(save, 'save_record', wraps=save.save_record) as door:
        assert _approve(admin, one).status_code == 200
    [(args, kwargs)] = [(c.args, c.kwargs) for c in door.call_args_list if kwargs_model(c) == 'order']
    actor, sent = args
    assert actor.user.role == 'admin' and actor.kind in ('user', 'staff')
    assert sent == {'id': bundle.response['order_id'], 'status': 'released'} or sent['status'] == 'released'
    order = Order.objects.get(pk=bundle.response['order_id'])
    assert order.status == 'released' and order.refs['links']['bundle'][0]['status'] == 'approved'


def kwargs_model(call):
    return call.kwargs.get('model_key') or (call.args[1] or {}).get('model_name')


def test_an_order_that_cannot_be_released_refuses_the_approval_in_the_doors_words(monkeypatch):
    from apps.transactions.services import validate_status
    admin = _admin()
    one, bundle = _one_received_order(admin)
    monkeypatch.setattr(validate_status, 'incomplete', lambda obj, model_key, lines: ['customer'])

    refused = _approve(admin, one)

    assert refused.status_code == 409 and 'incomplete_document' in str(refused.json()), refused.content
    order = Order.objects.get(pk=bundle.response['order_id'])
    bundle.refresh_from_db()
    assert order.status == 'planned' and order.refs['links']['bundle'][0]['status'] == 'pending-approval'
    assert not bundle.response.get('approved') and bundle.config['acted_by']['verb'] == 'imported'


@pytest.mark.parametrize('moved_to', ['canceled', 'in-progress', 'complete', 'released'])
def test_a_second_approval_is_refused_and_leaves_the_order_where_it_is(moved_to):
    """Final read of fix/w13, F2: a retry set the order back to released and called the buyer again."""
    admin = _admin()
    one, bundle = _one_received_order(admin)
    assert _approve(admin, one).status_code == 200
    Order.objects.filter(pk=bundle.response['order_id']).update(status=moved_to)
    bundle.refresh_from_db()
    before = bundle.response

    with mock.patch('apps.sync.views.po_so_bundle.http_requests.post') as called:
        again = admin.post(f'/wcapi/sync/bundle/{one}/approve/', {}, format='json')

    assert again.status_code == 409 and 'already_approved' in str(again.json()), again.content
    assert 'approved already' in str(again.json()) and not called.called
    assert Order.objects.get(pk=bundle.response['order_id']).status == moved_to
    bundle.refresh_from_db()
    assert bundle.response == before


@pytest.mark.parametrize('status', ['canceled', 'in-progress', 'complete'])
def test_a_first_approval_does_not_bring_back_an_order_that_moved_on(status):
    admin = _admin()
    one, bundle = _one_received_order(admin)
    Order.objects.filter(pk=bundle.response['order_id']).update(status=status)

    refused = _approve(admin, one)

    assert refused.status_code == 409 and 'status_not_releasable' in str(refused.json()), refused.content
    assert status in str(refused.json())
    assert Order.objects.get(pk=bundle.response['order_id']).status == status
    bundle.refresh_from_db()
    assert not bundle.response.get('approved')


@pytest.mark.parametrize('status', ['planned', 'signoff-request', 'on-hold', 'released'])
def test_an_order_the_status_rule_lets_go_to_released_is_approved(status):
    """Released by hand first: the approval still marks the bundle and tells the buyer."""
    admin = _admin()
    one, bundle = _one_received_order(admin)
    Order.objects.filter(pk=bundle.response['order_id']).update(status=status)
    assert _approve(admin, one).status_code == 200
    assert Order.objects.get(pk=bundle.response['order_id']).status == 'released'
    bundle.refresh_from_db()
    assert bundle.response['approved'] is True
