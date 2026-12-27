"""Packing at the bench (Bill, 2026-12-26, Q611: "Lets build these. It was very useful.").

Found by running the old commands on demo data: a pack took more than was left, the pick list
still offered goods in a box, a deleted invoice left its order unable to ship, and nothing took a
pack back.
"""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.services.door import Actor, Refused
from apps.core.services.verbs import run_command

pytestmark = pytest.mark.django_db


def _item(ida, *, weight=None, carton=None):
    from apps.products.models import Item
    shipping = {}
    if weight:
        shipping['weight'] = {'value': weight, 'unit': 'lb'}
    if carton:
        shipping['pack'] = {'qty': carton, 'uom': 'EA'}
    return Item.objects.create(name=ida, ida=ida, quantity={'on_hand': 500}, prefs={'shipping': shipping})


def _order(*lines):
    from apps.transactions.models import Order, OrderLine
    from apps.orgs.models import OrgBase
    buyer = OrgBase.objects.create(company='Bench Buyer', org_type='customer', is_active=True, security_level=1)
    order = Order.objects.create(security_level=1, status='released', customer=buyer, terms='N30')
    return order, [OrderLine.objects.create(
        order=order, line_number=n * 10, line_type='product', item_fk=item, item={'item_id': item.pk, 'ida_item': item.ida},
        quantity={'active': qty}, price={'unit': 5, 'precision': 2}) for n, (item, qty) in enumerate(lines, 1)]


def _do(order, verb, **data):
    return run_command(Actor.system(source='command'), verb, 'order', order.pk, data)


def _pack(order, *items, **box):
    """One package of these (line, quantity) pairs, to invoice."""
    return _do(order, 'pack', packages=[{'items': [{'line_id': l.pk, 'quantity': q} for l, q in items], **box}])


def _refused(order, verb, **data):
    with pytest.raises(Refused) as caught:
        _do(order, verb, **data)
    return caught.value.code


def _refused_box(order, *items, **box):
    with pytest.raises(Refused) as caught:
        _pack(order, *items, **box)
    return caught.value.code


def _on(invoice):
    """The packages on this invoice."""
    from apps.transactions.services.fulfillment.packages import standing
    return list(standing(invoice_id=invoice.pk))


def _boxes(order):
    """The order's packages that are on an invoice."""
    from apps.transactions.services.fulfillment.packages import standing
    return list(standing(order_id=order.pk, invoice_id__gt=0))


def _client(role='admin'):
    client = APIClient()
    client.force_authenticate(user=Contact.objects.create(email=f'{role}-pack@example.com', role=role))
    return client


def test_a_box_takes_no_more_than_the_line_has_left_counting_other_boxes():
    order, [line] = _order((_item('BOLT'), 10))
    _pack(order, (line, 6))
    assert _refused_box(order, (line, 5)) == 'more_than_left'
    assert _refused_box(order, (line, 3), (line, 3)) == 'more_than_left'
    box = {'items': [{'line_id': line.pk, 'quantity': 3}]}
    assert _refused(order, 'pack', packages=[box, box]) == 'more_than_left'
    assert len(_boxes(order)) == 1
    _pack(order, (line, 4))
    assert [p.ida for p in _boxes(order)] == [f'{order.ida}-b1', f'{order.ida}-b2']


def test_a_line_of_another_order_a_negative_and_an_empty_box_are_refused():
    order, [line] = _order((_item('BOLT'), 10))
    _other, [theirs] = _order((_item('NUT'), 10))
    assert _refused_box(order, (theirs, 1)) == 'not_on_order'
    assert _refused_box(order, (line, -1)) == 'not_a_quantity'
    assert _refused_box(order, (line, 0)) == 'empty_box'
    for nothing in ({}, {'packages': []}, {'packages': 'one'}, {'packages': ['one']}, {'packages': [{'boxes': 1}]}):
        assert _refused(order, 'pack', **nothing) in ('nothing_to_pack', 'not_a_package_field')
    assert _boxes(order) == []


def test_the_pick_list_leaves_out_what_was_packed():
    order, [a, b] = _order((_item('BOLT'), 10), (_item('NUT'), 4))
    _pack(order, (a, 7), (b, 4))
    assert [(l['line_id'], l['qty']) for l in _do(order, 'pick')['lines']] == [(a.pk, 3)]


def test_the_bench_checks_each_box_before_they_are_invoiced_together():
    from apps.transactions.models import Invoice, Package
    order, [line] = _order((_item('BOLT', weight=2), 10))
    boxes = [{'items': [{'line_id': line.pk, 'quantity': 6}], 'weight': 12}, {'items': [{'line_id': line.pk, 'quantity': 4}]}]
    assert [p['ida'] for p in _do(order, 'packing', packages=boxes[:1])['checked']] == [f'{order.ida}-b1']
    assert _refused(order, 'packing', packages=[boxes[0], {**boxes[1], 'weight': 1}]) == 'weight_differs'
    assert not Invoice.objects.exists() and not Package.objects.exists(), 'a check writes nothing'
    made = _do(order, 'pack', packages=boxes)
    invoice = Invoice.objects.get()
    assert made['packages'] == [p.pk for p in _on(invoice)] and invoice.lines.get().quantity['active'] == 10
    assert [p.measure['weight'] for p in _on(invoice)] == [12, 8]
    assert not {'packages', 'package_count'} & set(invoice.shipping), 'the package is the one record'


def test_full_cartons_are_made_over_every_line_of_the_item():
    """100 of an item packed 12 to a carton: 8 cartons, and 4 left for a box by hand."""
    item = _item('BOLT', weight=0.5, carton=12)
    order, [a, _nut, b] = _order((item, 30), (_item('NUT'), 5), (item, 70))
    answer = _do(order, 'pack', packages=[{'cartons': {'item_id': item.pk, 'quantity': 100}}])
    boxes = _boxes(order)
    assert len(answer['packages']) == 8 and answer['left_over'] == 4
    assert {sum(i['quantity'] for i in p.contents['items']) for p in boxes} == {12} and boxes[0].measure['weight'] == 6
    assert [i['line_id'] for i in boxes[2].contents['items']] == [a.pk, b.pk], 'the third carton holds the last of one line'
    assert _refused(order, 'pack', packages=[{'cartons': {'item_id': item.pk, 'quantity': 12}}]) == 'more_than_left'
    assert _refused(order, 'pack', packages=[{'cartons': {'item_id': _nut.item_fk_id, 'quantity': 5}}]) == 'no_carton_quantity'


def test_a_weight_that_does_not_fit_its_goods_is_refused_until_it_is_confirmed():
    order, [line] = _order((_item('BOLT', weight=2), 20))
    assert _refused_box(order, (line, 5), weight=8) == 'weight_differs'       # 10 lb of goods: one is missing
    assert _refused_box(order, (line, 5), weight=11) == 'weight_differs'      # a carton is entered, not guessed
    assert _refused_box(order, (line, 5), weight=11, tare=11) == 'carton_weighs_more'
    _pack(order, (line, 5), weight=11, tare=1)
    _pack(order, (line, 5), weight=8, confirm_weight=True)
    boxes = _boxes(order)
    assert [(p.measure['weight'], p.measure['goods_weight'], p.measure['tare'], p.measure['weight_confirmed']) for p in boxes] == [
        (11, 10, 1, False), (8, 10, 0, True)]
    order.refresh_from_db()
    assert 'confirmed' in order.comments['process'][-1]['mgs']


@pytest.mark.parametrize('units,each,heavy,passes', [
    (10, 1, 13, False), (10, 1, 11, False), (10, 1, 9, False), (10, 1, 10.2, True), (10, 1, 10.4, False),   # 3 percent of 10
    (100, 0.1, 10.1, False), (100, 0.1, 9.9, False), (100, 0.1, 10.04, True)])                              # half of one unit
def test_one_unit_too_many_or_too_few_is_seen(units, each, heavy, passes):
    order, [line] = _order((_item('BOLT', weight=each), units))
    box = {'items': [{'line_id': line.pk, 'quantity': units}], 'weight': heavy + 1.5, 'tare': 1.5}
    if passes:
        assert _do(order, 'packing', packages=[box])['checked'][0]['measure']['weight_confirmed'] is False
    else:
        assert _refused(order, 'packing', packages=[box]) == 'weight_differs'


def test_the_lightest_unit_in_the_package_sets_how_close_the_weight_must_be():
    order, [heavy, light] = _order((_item('MOTOR', weight=50), 4), (_item('WASHER', weight=0.5), 4))
    assert _refused_box(order, (heavy, 2), (light, 4), weight=101.5) == 'weight_differs'      # one washer short
    _pack(order, (heavy, 2), (light, 4), weight=102.2)


def test_who_confirmed_a_weight_and_when_is_kept_on_every_package():
    from apps.transactions.models import Package
    order, [line] = _order((_item('BOLT', weight=2), 60))
    client = _client()
    box = {'items': [{'line_id': line.pk, 'quantity': 5}]}
    wrong = {**box, 'weight': 8, 'confirm_weight': True}
    answer = client.post(f'/wcapi/order/{order.pk}/pack/', {'close': False, 'packages': [box] * 6 + [wrong]}, format='json')
    assert answer.status_code == 200, answer.content
    order.refresh_from_db()
    assert 'confirmed' in order.comments['process'][-1]['mgs'], 'named first, however many there are'
    package = Package.objects.order_by('pk').last()
    first = package.measure
    assert (first['weight_confirmed'], first['confirmed_by']) == (True, 'admin-pack@example.com') and first['dt_confirmed'] > 1790000000000
    assert 'admin-pack@example.com' in str(package.comments['process'])
    _do(order, 'pack', packages=[{'package_id': package.pk, 'tracking': '1Z9'}])
    package.refresh_from_db()
    assert package.measure == first and len(package.comments['process']) == 1, 'the same goods at the same weights stand as confirmed'
    invoice = package.invoice_id
    assert client.patch(f'/wcapi/invoice/{invoice}/', {'lines': [{'id': _invoice_line(invoice), '_dirty': True, 'quantity': {'active': 4}}]},
                        format='json').status_code == 200
    package.refresh_from_db()
    assert not package.measure['weight_confirmed'] and 'admin-pack@example.com' in str(package.comments['process'])


def _invoice_line(invoice_id):
    from apps.transactions.models import InvoiceLine
    return InvoiceLine.objects.get(invoice_id=invoice_id).pk


def test_an_item_with_no_weight_is_packed_unchecked():
    order, [a, b] = _order((_item('BOLT', weight=2), 5), (_item('NUT'), 5))
    _pack(order, (a, 1), (b, 1), weight=90)
    assert _boxes(order)[0].measure['goods_weight'] == 0 and not _boxes(order)[0].measure['weight_confirmed']


def test_a_scan_finds_the_line_with_some_left_by_number_or_bar_code():
    from apps.products.models import ItemXRef
    item, other = _item('BOLT'), _item('NUT')
    ItemXRef.objects.create(item=item, source='manufacturer', external_sku='MFR-77', refs={'codes': {'upc': '012345678905'}})
    order, [a, b] = _order((item, 2), (item, 3))
    assert [_do(order, 'packing', code=c)['found'] for c in ('BOLT', 'MFR-77', '012345678905')] == [a.pk] * 3
    _pack(order, (a, 2))
    assert _do(order, 'packing', code='BOLT')['found'] == b.pk
    _pack(order, (b, 3))
    assert _refused(order, 'packing', code='BOLT') == 'fully_packed'
    assert _refused(order, 'packing', code=other.ida) == 'not_on_order'
    assert _refused(order, 'packing', code='NOPE') == 'unknown_code'


def test_the_screen_reads_its_lines_and_boxes_through_the_door_and_a_customer_does_not_pack():
    order, [line] = _order((_item('BOLT', weight=2, carton=12), 24))
    client = _client()
    packed = client.post(f'/wcapi/order/{order.pk}/pack/', {'packages': [{'items': [{'line_id': line.pk, 'quantity': 4}]}]}, format='json')
    assert packed.status_code == 200, packed.content
    seen = client.post(f'/wcapi/order/{order.pk}/packing/', {}, format='json').json()['data']['result']
    [row] = seen['lines']
    assert (row['ordered'], row['packed'], row['left'], row['weight_each'], row['carton']) == (24, 4, 20, 2, 12)
    assert seen['packages'][0]['contents']['items'][0]['quantity'] == 4
    assert [i['id'] for i in seen['invoices']] == [seen['packages'][0]['invoice_id']]
    asked = _client('customer').post(f'/wcapi/order/{order.pk}/pack/', {'items': []}, format='json')
    assert asked.status_code in (403, 404)


# ── The shipped role data (found on the screen: the box was packed and the list stayed empty) ──
# The stored sets are written, not built from the schema as the seed's are, so a new leaf is in
# none of them until it is added.

def _shipped(name, key):
    import json
    from pathlib import Path
    rows = json.loads((Path(__file__).resolve().parents[1] / name).read_text())['settings']
    return next(s for s in rows if s.get('purpose') == 'wc:model' and s.get('parent_model') == key)['config']['access']


@pytest.mark.parametrize('role', ['admin', 'warehouse'])
def test_a_packer_sees_the_box_and_sets_a_weight_on_the_shipped_role_data(role):
    from apps.core.models import Setting
    from apps.core.services import access
    for key in ('order', 'order_line', 'item', 'invoice', 'invoice_line', 'package'):
        setting = Setting.objects.get(purpose='wc:model', parent_model=key)
        Setting.objects.filter(pk=setting.pk).update(config={**setting.config, 'access': _shipped('init-bundle.json', key)})
    access.clear_cache()
    item = _item('BOLT', carton=12)
    type(item).objects.filter(pk=item.pk).update(security_level=1)
    order, [line] = _order((item, 24))
    type(line).objects.filter(pk=line.pk).update(security_level=1)
    client = _client(role)
    try:
        saved = client.put(f'/wcapi/item/{item.pk}/', {'prefs': {'shipping': {'weight': {'value': 2, 'unit': 'lb'}}}}, format='json')
        assert saved.status_code == 200, saved.content
        packed = client.post(f'/wcapi/order/{order.pk}/pack/', {'packages': [{'items': [{'line_id': line.pk, 'quantity': 4}]}]}, format='json')
        assert packed.status_code == 200, packed.content
        seen = client.post(f'/wcapi/order/{order.pk}/packing/', {}, format='json').json()['data']['result']
        [row], [box] = seen['lines'], seen['packages']
        assert (row['packed'], row['left'], row['weight_each'], row['carton']) == (4, 20, 2, 12)
        assert (box['ida'], box['measure']['goods_weight'], box['contents']['items'][0]['line_id']) == (f'{order.ida}-b1', 8, line.pk)
    finally:
        access.clear_cache()


# ── A copy of a document, and a packer who is outside the company ────────────

def test_a_copy_of_a_shipped_invoice_has_no_boxes_and_is_not_shipped():
    from apps.transactions.models import Invoice
    order, [line] = _order((_item('BOLT', weight=2), 10))
    _pack(order, (line, 6))
    shipped = Invoice.objects.get(parent_model='order', parent_id=order.pk)
    Invoice.objects.filter(pk=shipped.pk).update(shipping={
        **shipped.shipping, 'carrier': 'UPS', 'status': 'shipped', 'dt_shipped': 1790000000000, 'costs': {'actual': 9}})
    for model, pk in ((Invoice, shipped.pk),):
        answer = run_command(Actor.system(source='command'), 'clone', model._meta.model_name, pk, {})
        copy = model.objects.get(pk=answer['clone_id'])
        copied = copy.shipping
        assert (_on(copy), copied['status']) == ([], ''), model
        assert not copied['dt_shipped'] and not copied['weight'].get('gross') and not copied['costs'].get('actual'), model


@pytest.mark.parametrize('role', ['customer', 'rep'])
@pytest.mark.parametrize('verb', ['pick', 'packing'])
def test_the_bench_is_the_companys_own(role, verb):
    order, _lines = _order((_item('BOLT'), 10))
    answer = _client(role).post(f'/wcapi/order/{order.pk}/{verb}/', {}, format='json')
    assert answer.status_code == 403 and 'command_not_permitted' in str(answer.content), answer.content


def test_a_locked_order_is_shown_and_not_packed():
    order, [line] = _order((_item('BOLT'), 10))
    client = _client()
    locked = client.post(f'/wcapi/order/{order.pk}/lock/', {'reason': 'Credit hold'}, format='json')
    assert locked.status_code == 200, locked.content
    assert client.post(f'/wcapi/order/{order.pk}/packing/', {}, format='json').status_code == 200
    answer = client.post(f'/wcapi/order/{order.pk}/pack/', {'packages': [{'items': [{'line_id': line.pk, 'quantity': 1}]}]}, format='json')
    assert answer.status_code in (403, 409) and 'Credit hold' in str(answer.content), answer.content
    assert _boxes(order) == []


def test_packing_moves_stock_by_a_pending_and_a_completed_order_has_nothing_to_pack():
    from apps.core.models import Pending
    item = _item('BOLT')
    order, [line] = _order((item, 10))
    before = Pending.objects.count()
    _pack(order, (line, 6))
    assert Pending.objects.count() > before
    item.refresh_from_db()
    assert item.quantity['on_hand'] == 494
    _do(order, 'complete', confirm_open_lines=1)
    assert _refused_box(order, (line, 1)) == 'more_than_left'
