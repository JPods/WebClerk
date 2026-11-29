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


def test_a_role_that_cannot_edit_purchases_cannot_send_one():
    po, conn, _ = _purchase_and_connection()
    _grant('purchase', 'support', {'view': ['id', 'status', 'vendor_id'], 'edit': [], 'scope': {}})
    response, post = _send(_client('support'), po, conn)
    assert response.status_code == 403 and not post.called


def test_a_purchaser_sends_only_over_the_vendors_own_connection():
    """A purchase editor may send over a Connection that speaks for the purchase's vendor;
    any other Connection is the admin's to choose."""
    po, other_conn, vendor = _purchase_and_connection(scope={})
    _grant('purchase', 'production', {'view': ['id', 'status', 'vendor_id', 'ida'],
                                      'edit': ['status'], 'scope': {}})
    response, post = _send(_client('production'), po, other_conn)
    assert response.status_code == 403 and not post.called
    assert 'admin' in str(response.content)

    other_conn.scope = {'vendor': [vendor.pk]}
    other_conn.save()
    response, post = _send(_client('production'), po, other_conn)
    assert response.status_code == 201, response.content
    assert post.called


def test_an_admin_sends_over_any_connection():
    po, conn, _ = _purchase_and_connection()
    response, post = _send(_client('admin'), po, conn)
    assert response.status_code == 201, response.content
    assert post.called and response.json()['data']['sent'] is True


# ── M3 bundle approval ──────────────────────────────────────────────────

def _received_bundle():
    from apps.sync.models import Bundle, Connection
    from apps.transactions.models import Order
    order = Order.objects.create(ida='SO-BUNDLE', status='planned', security_level=1)
    conn = Connection.objects.create(name='Buyer', type='api', status='active')
    Bundle.objects.create(connection=conn, direction='pull', model_name='order',
                          config={'bundle_uuid': 'b-uuid-1'}, response={'order_id': order.pk})
    return order


def _approve(role):
    """Called on the view: /wcapi/sync/bundle/<uuid>/approve/ is shadowed today by the
    range-query route (wcapi/<model>/<field>/<from>/<to>/), so no request reaches it. The role
    check is in place for when the route is reached again."""
    from rest_framework.test import APIRequestFactory, force_authenticate
    from apps.sync.views.po_so_bundle import BundleApproveView
    user = Contact.objects.create(email=f'{role}-{Contact.objects.count()}@example.com', role=role)
    request = APIRequestFactory().post('/wcapi/sync/bundle/b-uuid-1/approve/', {}, format='json')
    force_authenticate(request, user=user)
    with mock.patch('apps.sync.views.po_so_bundle.http_requests.post') as post:
        response = BundleApproveView.as_view()(request, bundle_uuid='b-uuid-1')
    response.render()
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
