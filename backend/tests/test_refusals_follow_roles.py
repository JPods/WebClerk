"""What a refusal lists passes the same projection as an answer (review of fix/w11).

order~complete refused with the purchases and work orders made from the order, and order~close
with the order's invoices: ids, numbers and statuses, to a caller who could not open them. A
refusal's rows are now declared (register_command refused=) and go to a caller who could read
each; its plain words pass as before.
"""
import pytest

from apps.core.models import Setting
from apps.core.services import access
from apps.orgs.models import OrgBase
from apps.transactions.models import Invoice, Order, OrderLine, Purchase
from tests.command_roles import login, rep_of, run, shipped_access  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def buyer(shipped_access):
    return OrgBase.objects.create(company='Refusal Buyer', org_type='customer', is_active=True, security_level=1)


def _order(buyer):
    order = Order.objects.create(customer_id=buyer.pk, rep_id=buyer.rep_id, security_level=1, status='released')
    OrderLine.objects.create(order=order, line_number=1, item={'ida_item': 'REF-1'}, quantity={'active': 5},
                             price={'unit': 10.0, 'precision': 2})
    made = Purchase.objects.create(parent_model='order', parent_id=order.pk, status='released', security_level=1,
                                   ida='PO-REFUSAL')
    return order, made


def _refused(response, code):
    assert response.status_code == 409 and response.json()['error']['code'] == code, response.content
    return response.json()['error']


def test_a_rep_is_told_the_open_lines_and_not_the_purchase_made_from_them(buyer):
    _rep, rep = rep_of(buyer)
    order, made = _order(buyer)

    response = run(rep, 'order', order.pk, 'complete')

    found = _refused(response, 'open_lines')
    assert found['open_line_count'] == 1 and found['completing_does']
    assert [(l['item'], l['remaining']) for l in found['open_lines']] == [('REF-1', 5.0)]
    assert found['made_from_left_open'] == [] and 'PO-REFUSAL' not in response.content.decode()


def test_an_employee_is_still_told_the_purchase(buyer):
    order, made = _order(buyer)

    found = _refused(run(login('sales')[1], 'order', order.pk, 'complete'), 'open_lines')

    assert found['made_from_left_open'] == [{'model': 'purchase', 'id': made.pk, 'ida': 'PO-REFUSAL', 'status': 'released'}]
    assert found['value'] == 50.0


def test_the_report_of_a_completed_order_names_the_purchase_only_to_a_caller_who_reads_it(db):
    # With the lists a test database starts with: the shipped lists let no role write
    # lines.quantity.cancel, so there completing an order with open lines is refused (reported).
    buyer = OrgBase.objects.create(company='Report Buyer', org_type='customer', is_active=True, security_level=1)
    order, made = _order(buyer)
    Purchase.objects.filter(pk=made.pk).update(security_level=5)        # above what an agent reads

    response = run(login('agent')[1], 'order', order.pk, 'complete', {'confirm_open_lines': 1})

    assert response.status_code == 200, response.content
    result = response.json()['data']['result']
    assert result['completed_lines'] == 1 and result['report']['lines'][0]['cancel'] == 5.0
    assert result['made_from_left_open'] == [] and result['report']['made_from_left_open'] == []
    assert 'PO-REFUSAL' not in response.content.decode()


def test_closing_names_the_orders_invoices_only_to_a_caller_who_reads_them(buyer):
    _rep, rep = rep_of(buyer)
    order, _made = _order(buyer)
    # An invoice of the order that is not this rep's to read.
    other = OrgBase.objects.create(company='Another Rep Co', org_type='rep', is_active=True)
    invoice = Invoice.objects.create(parent_model='order', parent_id=order.pk, customer_id=buyer.pk,
                                     rep_id=other.pk, security_level=1, ida='INV-REFUSAL')
    body = {'status': 'canceled', 'reason': 'the customer changed their mind'}

    # A rep changes no order that has an invoice (Q624): told that there is one, and not which.
    response = run(rep, 'order', order.pk, 'close', body)
    assert response.status_code == 403 and response.json()['error']['code'] == 'order_has_invoices'
    assert 'INV-REFUSAL' not in response.content.decode()

    # An employee whose own list of invoices does not reach this one.
    setting = Setting.objects.get(purpose='wc:model', parent_model='invoice')
    setting.config['access']['roles']['support']['scope'] = {'id': -1}
    setting.save()
    access.clear_cache()
    response = run(login('support')[1], 'order', order.pk, 'close', body)
    told = _refused(response, 'order_has_invoices')
    assert told['details'] == {'invoices': []} and 'INV-REFUSAL' not in response.content.decode()
    assert '1 invoice(s)' in response.json()['message']                     # that there is one, they are told

    seen = _refused(run(login('sales')[1], 'order', order.pk, 'close', body), 'order_has_invoices')
    assert [(i['id'], i['ida']) for i in seen['details']['invoices']] == [(invoice.pk, 'INV-REFUSAL')]


def test_rows_a_refusal_does_not_declare_are_left_out_and_said(db, monkeypatch):
    from apps.core.services import field_projection, verbs
    from apps.core.services.door import Refused
    from apps.products.models import Item
    item = Item.objects.create(name='Refuses', ida='REF-ITEM', security_level=1)

    def base(ctx):
        raise Refused(409, 'not_now', 'Not now.', {'max': 3, 'ids': [1, 2], 'people': [{'name': 'Someone'}]})
    monkeypatch.setitem(verbs.COMMANDS, ('item', 'recalc'), verbs.command_spec('item', base))
    noted = []
    monkeypatch.setattr(field_projection, 'refusal_not_declared', lambda *said: noted.append(said))

    response = run(login('agent')[1], 'item', item.pk, 'recalc')

    assert response.status_code == 409 and response.json()['error']['details'] == {'max': 3, 'ids': [1, 2]}
    assert noted == [('item', 'recalc', 'people')]
