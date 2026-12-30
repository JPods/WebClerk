"""Family 3 door commands (Bill, 2026-11-29): <document>~recalc, <line>~recalc, <line>~reprice.
Each fires its hooks and writes the audit Log; the _manage names are thin callers."""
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
def order():
    from apps.orgs.models import Customer
    from apps.products.models import Item
    from apps.transactions.models import Order, OrderLine
    customer = Customer.objects.create(company='Recalc Co')
    item = Item.objects.create(name='Widget', ida='RC-1', price={'retail': 12.0})
    o = Order.objects.create(customer_id=customer.pk, security_level=1, status='released')
    line = OrderLine.objects.create(order=o, line_number=10, item={'item_id': item.pk, 'ida': 'RC-1'},
                                    item_fk=item, quantity={'active': 2}, price={'unit': 10.0, 'precision': 2})
    return o, line, item


def _behaviour(model):
    from apps.core.services.behaviours import behaviour_for
    return type(behaviour_for(model))


def _hooks(model, verb):
    cls = _behaviour(model)
    return mock.patch.object(cls, f'before_{verb}', create=True), mock.patch.object(cls, f'after_{verb}', create=True)


def test_document_recalc_recomputes_totals_and_fires_hooks(order):
    o, line, _item = order
    b, a = _hooks('order', 'recalc')
    with b as before, a as after:
        response = _client().post(f'/wcapi/order/{o.pk}/recalc/', {}, format='json')
    assert response.status_code == 200, response.content
    assert before.call_count == 1 and after.call_count == 1
    o.refresh_from_db()
    assert float((o.totals or {}).get('subtotal') or (o.totals or {}).get('amount') or o.total or 0) == 20.0


def test_line_recalc_saves_the_line_and_its_documents_totals(order):
    o, line, _item = order
    b, a = _hooks('order_line', 'recalc')
    with b as before, a as after:
        response = _client().post(f'/wcapi/order_line/{line.pk}/recalc/', {}, format='json')
    assert response.status_code == 200, response.content
    assert before.call_count == 1 and after.call_count == 1
    assert response.json()['data']['result']['line']['line_id'] == line.pk


def test_line_reprice_prices_by_the_customer_and_refuses_a_fixed_line(order):
    o, line, item = order
    with mock.patch('apps.products.services.price_resolver.resolve_price',
                    return_value=mock.Mock(price=12.0, resolved_by='retail', below_margin_floor=False)), \
         mock.patch('apps.products.services.price_resolver.flag_below_margin'):
        response = _client().post(f'/wcapi/order_line/{line.pk}/reprice/', {}, format='json')
    assert response.status_code == 200, response.content
    result = response.json()['data']['result']
    assert result['repriced'] and (result['old'], result['new']) == (10.0, 12.0)
    line.refresh_from_db()
    assert line.price['unit'] == 12.0
    # Lines are not audited models; their document is (audit_signals.AUDITED_MODELS): the reprice
    # changes the order's totals, and that is its change report.
    assert Log.objects.filter(purpose='audit', model_name__iexact='order', record_id=o.pk).exists()
    line.price = {**line.price, 'is_fixed': True}
    line.save()
    refused = _client().post(f'/wcapi/order_line/{line.pk}/reprice/', {}, format='json')
    assert refused.status_code == 409 and 'line_price_kept' in str(refused.content)


def test_manage_recalc_names_are_thin_callers(order):
    o, line, _item = order
    client = _client()
    b, _a = _hooks('order', 'recalc')
    with b as before:
        r = client.post('/wcapi/_manage/', {'action': 'recalculate_totals',
                                            'params': {'transaction_id': o.pk, 'model_name': 'order'}}, format='json')
    assert r.status_code == 200, r.content
    assert before.call_count == 1
    b, _a = _hooks('order_line', 'recalc')
    with b as before:
        r = client.post('/wcapi/_manage/', {'action': 'recalculate_line',
                                            'params': {'line_id': line.pk, 'model_name': 'order_line'}}, format='json')
    assert r.status_code == 200, r.content
    assert before.call_count == 1


def test_a_role_that_cannot_edit_orders_does_not_recalc(order):
    from tests.test_order_commands import _grant
    o = order[0]
    _grant('order', 'sales', {'view': ['id', 'status'], 'edit': [], 'scope': {}})
    assert _client('sales').post(f'/wcapi/order/{o.pk}/recalc/', {}, format='json').status_code == 403


# ── <document>~close (the lead, 2026-11-29) ──────────────────────────────

def test_an_order_closes_only_to_canceled_and_complete_names_order_complete(order):
    o = order[0]
    client = _client()
    refused = client.post(f'/wcapi/order/{o.pk}/close/', {'status': 'complete', 'reason': 'done'}, format='json')
    assert refused.status_code == 409 and 'Workflow, Complete on the order' in refused.json()['message']      # as the screen spells it
    b, a = _hooks('order', 'close')
    with b as before, a as after:
        response = client.post(f'/wcapi/order/{o.pk}/close/', {'status': 'canceled', 'reason': 'customer withdrew'},
                               format='json')
    assert response.status_code == 200, response.content
    assert before.call_count == 1 and after.call_count == 1
    o.refresh_from_db()
    assert o.status == 'canceled' and o.metadata['closed']['reason'] == 'customer withdrew'
    assert Log.objects.filter(purpose='audit', model_name__iexact='order', record_id=o.pk).exists()


def test_an_order_with_a_live_invoice_is_not_canceled_until_the_invoice_is_void(order):
    """Bill, 2026-11-30: canceling an order "can only be done if there are no journalized invoices
    for that order. In which case the invoices would have to first be canceled, then the order." """
    from apps.transactions.models import Invoice
    o = order[0]
    invoice = Invoice.objects.create(customer_id=o.customer_id, security_level=1, status='released',
                                     parent_model='order', parent_id=o.pk, dt_journaled=1796000000000)
    client = _client()
    body = {'status': 'canceled', 'reason': 'customer withdrew'}
    response = client.post(f'/wcapi/order/{o.pk}/close/', body, format='json')
    assert response.status_code == 409 and response.json()['error']['code'] == 'order_has_invoices'
    assert 'unjournalize' in str(response.json())
    o.refresh_from_db()
    assert o.status != 'canceled'
    Invoice.objects.filter(pk=invoice.pk).update(status='void', dt_journaled=0)
    assert client.post(f'/wcapi/order/{o.pk}/close/', body, format='json').status_code == 200
    o.refresh_from_db()
    assert o.status == 'canceled'


def test_a_purchase_closes_complete_and_a_reason_is_required():
    from apps.transactions.models import Purchase
    p = Purchase.objects.create(security_level=1, status='released')
    client = _client()
    assert client.post(f'/wcapi/purchase/{p.pk}/close/', {'status': 'complete'}, format='json').status_code == 400
    assert client.post(f'/wcapi/purchase/{p.pk}/close/', {'status': 'complete', 'reason': 'received'},
                       format='json').status_code == 200
    p.refresh_from_db()
    assert p.status == 'complete'



@pytest.mark.parametrize('model', ['order', 'purchase'])
def test_close_without_a_status_is_refused_never_a_default(order, model):
    from apps.transactions.models import Purchase
    record = order[0] if model == 'order' else Purchase.objects.create(security_level=1, status='released')
    response = _client().post(f'/wcapi/{model}/{record.pk}/close/', {'reason': 'x'}, format='json')
    assert response.status_code == 409 and 'close_status_required' in str(response.content)
    if model == 'order':
        assert 'choose Workflow, Complete' in response.json()['message']
    record.refresh_from_db()
    assert record.status == 'released'
