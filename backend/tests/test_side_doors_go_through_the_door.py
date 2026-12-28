"""Side doors past the gates (security audit 2026-11-29, H4, H5, M3, M4; Bill approved 11-29).

- H4 document download decided access on its own: a level-0 document went to any login.
- H5 any login could build a bundle from any purchase and send it over any Connection.
- M3 any login could release the sales order made from a received bundle.
- M4 any login could overwrite a Report's form with its library copy.

Each now asks the door (access.block_for and visible_queryset) or checks the role named in the
report. No partner is ever reached: the outbound call is mocked.
"""
import base64
from unittest import mock

import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.services import access

pytestmark = pytest.mark.django_db


def _client(role, **extra):
    user = Contact.objects.create(email=f'{role}-{Contact.objects.count()}@example.com', role=role, **extra)
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _grant(model_key, role, block):
    from apps.core.models.setting import Setting
    setting = Setting.objects.filter(purpose='wc:model', parent_model=model_key).first()
    config = dict(setting.config or {})
    acc = dict(config.get('access') or {})
    acc['roles'] = {**(acc.get('roles') or {}), role: block}
    config['access'] = acc
    setting.config = config
    setting.save(update_fields=['config'])
    access.clear_cache()


# ── H4 document download ────────────────────────────────────────────────

def _document(**kw):
    from apps.docs.models import Document
    body = base64.b64encode(b'the bytes').decode('ascii')
    return Document.objects.create(name='t.txt', mime_type='text/plain',
                                   config={'inline_content_b64': body}, **kw)


def _download(client, doc):
    return client.get(f'/wcapi/document/{doc.pk}/download/')


def test_a_customer_the_door_shows_no_documents_cannot_download_one():
    doc = _document(security_level=0)
    response = _download(_client('customer'), doc)
    assert response.status_code == 404
    assert b'the bytes' not in b''.join(getattr(response, 'streaming_content', [response.content]))


def test_a_document_above_the_readers_level_is_not_served():
    _grant('document', 'warehouse', {'view': ['id', 'name'], 'edit': [], 'scope': {}})
    doc = _document(security_level=9)
    assert _download(_client('warehouse'), doc).status_code == 404


def test_an_admin_downloads():
    doc = _document(security_level=1)
    from tests.helpers.athena import athena_clears
    athena_clears()                         # no stamp, no file (Bill, 2026-11-29)
    response = _download(_client('admin'), doc)
    assert response.status_code == 200 and response.content == b'the bytes'


# ── H5 purchase sent to a partner ───────────────────────────────────────

def _purchase_and_connection(scope=None):
    from apps.orgs.models import Vendor
    from apps.products.models import Item
    from apps.sync.models import Connection
    from apps.transactions.models import Purchase, PurchaseLine
    vendor = Vendor.objects.create(company='Partner Vendor')
    item = Item.objects.create(name='Widget')
    po = Purchase.objects.create(ida='PO-SEND', vendor_id=vendor.pk, security_level=1)
    PurchaseLine.objects.create(purchase=po, item={'item_id': item.pk, 'description': 'Widget'},
                                quantity={'active': 1}, cost={'unit': 4.00})
    conn = Connection.objects.create(name='Partner', type='api', status='active', role='vendor',
                                     scope=scope if scope is not None else {},
                                     config={'endpoint': 'https://partner.invalid/wcapi/sync/receive/'})
    conn.set_sync_key('k-' + 'x' * 30)
    conn.save()
    return po, conn, vendor


def _ack():
    resp = mock.Mock(status_code=200, headers={'content-type': 'application/json'})
    resp.json.return_value = {'data': {'ack': True, 'bundle_id': 7}}
    return resp


def _send(client, po, conn):
    with mock.patch('apps.sync.views.po_so_bundle.http_requests.post', return_value=_ack()) as post:
        response = client.post(f'/wcapi/sync/po-to-so/{po.pk}/', {'connection_id': conn.pk}, format='json')
    return response, post


def test_a_customer_cannot_send_a_purchase():
    from apps.sync.models import Bundle
    po, conn, _ = _purchase_and_connection()
    bundles = Bundle.objects.count()
    response, post = _send(_client('customer'), po, conn)
    assert response.status_code in (403, 404), response.content
    assert not post.called
    assert Bundle.objects.count() == bundles


@pytest.mark.parametrize('role', ['production', 'sales', 'accounting', 'support', 'agent'])
def test_only_an_admin_sends_a_purchase(role):
    """Bill, 2026-11-29: "make sending a connection admin only for now" — any Connection, even
    the vendor's own, and even for a role that edits purchases."""
    po, conn, vendor = _purchase_and_connection(scope={})
    conn.scope = {'vendor': [vendor.pk]}
    conn.save()
    _grant('purchase', role, {'view': ['id', 'status', 'vendor_id', 'ida'], 'edit': ['status'], 'scope': {}})
    response, post = _send(_client(role, is_staff=True), po, conn)
    assert response.status_code == 403 and not post.called, response.content
    body = str(response.content)
    assert 'admin' in body and 'Connection Console' in body


def test_a_superuser_sends():
    po, conn, _ = _purchase_and_connection()
    response, post = _send(_client('user', is_superuser=True), po, conn)
    assert response.status_code == 201 and post.called, response.content


def test_an_admin_sends_over_any_connection():
    po, conn, _ = _purchase_and_connection()
    response, post = _send(_client('admin'), po, conn)
    assert response.status_code == 201, response.content
    assert post.called and response.json()['data']['sent'] is True


# ── M3 bundle approval ──────────────────────────────────────────────────

def _received_bundle(complete=True):
    """A received order; ``complete``: with what sales adds before it can be released (our customer and terms) and a line."""
    from apps.orgs.models import Customer
    from apps.sync.models import Bundle, Connection
    from apps.transactions.models import Order, OrderLine
    order = Order.objects.create(ida='SO-BUNDLE', status='planned', security_level=1)
    if complete:
        customer = Customer.objects.create(company='zz Buyer', security_level=1)
        Order.objects.filter(pk=order.pk).update(customer_id=customer.pk, terms='N30')
        OrderLine.objects.create(order=order, line_number=1, quantity={'active': 3}, price={'unit': 4.0})
    conn = Connection.objects.create(name='Buyer', type='api', status='active')
    Bundle.objects.create(connection=conn, direction='pull', model_name='order',
                          config={'bundle_uuid': 'b-uuid-1'}, response={'order_id': order.pk})
    return order


def _approve(role):
    """Through the URL: the route was shadowed by the range-query pattern until 2026-11-29."""
    with mock.patch('apps.sync.views.po_so_bundle.http_requests.post') as post:
        response = _client(role).post('/wcapi/sync/bundle/b-uuid-1/approve/', {}, format='json')
    return response, post


@pytest.mark.parametrize('role', ['customer', 'vendor', 'warehouse', 'rep'])
def test_only_sales_or_admin_approve_a_bundle(role):
    _grant('order', role, {'view': ['id', 'status', 'ida'], 'edit': ['status'], 'scope': {}})
    order = _received_bundle()
    response, post = _approve(role)
    assert response.status_code == 403, response.content
    order.refresh_from_db()
    assert order.status == 'planned' and not post.called


@pytest.mark.parametrize('role', ['sales', 'admin'])
def test_sales_and_admin_approve_a_bundle(role):
    if role == 'sales':
        _grant('order', 'sales', {'view': ['id', 'status', 'ida'], 'edit': ['status'], 'scope': {}})
    order = _received_bundle()
    response, _ = _approve(role)
    assert response.status_code == 200, response.content
    order.refresh_from_db()
    assert order.status == 'released'


@pytest.mark.parametrize('role', ['sales', 'admin'])
def test_an_incomplete_received_order_is_not_approved(role):
    from apps.sync.models import Bundle
    if role == 'sales':
        _grant('order', 'sales', {'view': ['id', 'status', 'ida'], 'edit': ['status'], 'scope': {}})
    order = _received_bundle(complete=False)
    response, post = _approve(role)
    assert response.status_code == 409 and not post.called, response.content
    said = str(response.json())
    assert 'incomplete_document' in said and 'no customer, no terms, no line' in said and 'add what it lacks' in said
    order.refresh_from_db()
    bundle = Bundle.objects.get(config__bundle_uuid='b-uuid-1')
    assert order.status == 'planned' and not bundle.response.get('approved') and 'acted_by' not in bundle.config


# ── M4 form restore ─────────────────────────────────────────────────────

def _report():
    from apps.core.models import Report
    return Report.objects.create(name='Invoice form', config={'form': {'mine': True},
                                                               'library_original': {'form': {'library': True}}})


@pytest.mark.parametrize('role', ['customer', 'sales', 'accounting'])
def test_only_admin_restores_a_form(role):
    report = _report()
    response = _client(role).post('/wcapi/sync/form-library/restore/', {'report_id': report.pk}, format='json')
    assert response.status_code == 403
    report.refresh_from_db()
    assert report.config['form'] == {'mine': True}


def test_an_admin_restores_a_form():
    report = _report()
    response = _client('admin').post('/wcapi/sync/form-library/restore/', {'report_id': report.pk}, format='json')
    assert response.status_code == 200, response.content
    report.refresh_from_db()
    assert report.config['form'] == {'library': True}


# ── the sync routes reach their views (shadowed by the range-query route until 2026-11-29) ──

@pytest.mark.parametrize('path,view', [
    ('/wcapi/sync/bundle/b-uuid-1/approve/', 'BundleApproveView'),
    ('/wcapi/sync/bundle/b-uuid-1/status/', 'BundleStatusView'),
    ('/wcapi/sync/po-status/7/b-uuid-1/', 'POStatusPollView'),
])
def test_each_sync_route_resolves_to_its_own_view(path, view):
    from django.urls import resolve
    match = resolve(path)
    assert getattr(match.func, 'view_class', match.func).__name__ == view


def test_the_range_query_route_is_gone():
    """No caller, and it dropped its own range (D2-10); the channel takes field__gte / __lte."""
    from django.urls import Resolver404, resolve
    with pytest.raises(Resolver404):
        resolve('/wcapi/order/dt_created/1/2/')


def test_the_status_route_wants_the_partner_key():
    _received_bundle()
    assert APIClient().get('/wcapi/sync/bundle/b-uuid-1/status/').status_code == 401


@pytest.mark.parametrize('role', ['sales', 'accounting', 'customer'])
def test_polling_a_partner_for_status_is_admin_only(role):
    """It calls the vendor over the Connection and writes the purchase: a sending act."""
    po, _conn, _ = _purchase_and_connection()
    with mock.patch('apps.sync.services.po_status_poll.poll_bundle_status') as poll:
        response = _client(role).post(f'/wcapi/sync/po-status/{po.pk}/b-uuid-1/', {}, format='json')
    assert response.status_code == 403 and not poll.called, response.content


def test_an_admin_polls_a_partner_for_status():
    po, _conn, _ = _purchase_and_connection()
    with mock.patch('apps.sync.services.po_status_poll.poll_bundle_status', return_value={'status': 'released'}) as poll:
        response = _client('admin').post(f'/wcapi/sync/po-status/{po.pk}/b-uuid-1/', {}, format='json')
    assert response.status_code == 200 and poll.called, response.content
