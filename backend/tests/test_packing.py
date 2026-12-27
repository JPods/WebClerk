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
    order = Order.objects.create(security_level=1, status='released')
    return order, [OrderLine.objects.create(
        order=order, line_number=n * 10, line_type='product', item_fk=item, item={'item_id': item.pk, 'ida_item': item.ida},
        quantity={'active': qty}, price={'unit': 5, 'precision': 2}) for n, (item, qty) in enumerate(lines, 1)]


def _do(order, verb, **data):
    return run_command(Actor.system(source='command'), verb, 'order', order.pk, data)


def _refused(order, verb, **data):
    with pytest.raises(Refused) as caught:
        _do(order, verb, **data)
    return caught.value.code


def _waiting(document):
    """The boxes on this document itself."""
    document.refresh_from_db()
    return document.shipping['packages']


def _boxes(order):
    """The order's boxes, on whatever they are: its invoices, then those on no invoice."""
    from apps.transactions.models import Invoice
    invoices = Invoice.objects.filter(parent_model='order', parent_id=order.pk).order_by('pk')
    return [b for doc in (*invoices, order) for b in _waiting(doc)]


def _client(role='admin'):
    client = APIClient()
    client.force_authenticate(user=Contact.objects.create(email=f'{role}-pack@example.com', role=role))
    return client


def test_a_box_takes_no_more_than_the_line_has_left_counting_other_boxes():
    order, [line] = _order((_item('BOLT'), 10))
    _do(order, 'pack', items=[{'line_id': line.pk, 'quantity': 6}])
    assert _refused(order, 'pack', items=[{'line_id': line.pk, 'quantity': 5}]) == 'more_than_left'
    assert _refused(order, 'pack', items=[{'line_id': line.pk, 'quantity': 3}, {'line_id': line.pk, 'quantity': 3}]) == 'more_than_left'
    assert len(_boxes(order)) == 1
    _do(order, 'pack', items=[{'line_id': line.pk, 'quantity': 4}])
    assert [b['id'] for b in _boxes(order)] == ['1', '2']


def test_a_line_of_another_order_a_negative_and_an_empty_box_are_refused():
    order, [line] = _order((_item('BOLT'), 10))
    _other, [theirs] = _order((_item('NUT'), 10))
    assert _refused(order, 'pack', items=[{'line_id': theirs.pk, 'quantity': 1}]) == 'not_on_order'
    assert _refused(order, 'pack', items=[{'line_id': line.pk, 'quantity': -1}]) == 'not_a_quantity'
    assert _refused(order, 'pack', items=[{'line_id': line.pk, 'quantity': 0}]) == 'empty_box'
    assert _refused(order, 'pack') == 'nothing_to_pack'
    assert _boxes(order) == []


def test_the_pick_list_leaves_out_what_is_in_a_box():
    order, [a, b] = _order((_item('BOLT'), 10), (_item('NUT'), 4))
    _do(order, 'pack', items=[{'line_id': a.pk, 'quantity': 7}, {'line_id': b.pk, 'quantity': 4}])
    assert [(l['line_id'], l['qty']) for l in _do(order, 'pick')['lines']] == [(a.pk, 3)]


def test_goods_or_the_whole_box_come_back_out():
    order, [a, b] = _order((_item('BOLT', weight=2), 10), (_item('NUT', weight=1), 4))
    _do(order, 'pack', items=[{'line_id': a.pk, 'quantity': 7}, {'line_id': b.pk, 'quantity': 4}], weight=19)
    _do(order, 'unpack', box='1', line_id=a.pk, quantity=2)
    [box] = _boxes(order)
    assert [i['quantity'] for i in box['items']] == [5, 4]
    assert box['weight'] == 14 and not box['weighed'], 'the typed weight was of the box as it was'
    assert _refused(order, 'unpack', box='1', line_id=a.pk, quantity=6) == 'not_in_box'
    _do(order, 'unpack', box='1')
    assert _boxes(order) == [] and _refused(order, 'unpack', box='1') == 'no_such_box'


def test_deleting_the_invoice_brings_its_boxes_back_and_they_are_invoiced_again():
    from apps.core.services.delete import delete_record
    from apps.transactions.models import Invoice
    order, [line] = _order((_item('BOLT'), 10))
    first = _do(order, 'pack', items=[{'line_id': line.pk, 'quantity': 6}], tracking='T1')
    assert _waiting(order) == []
    result = delete_record(Actor.system(source='command'), 'invoice', first['invoice_id'])
    assert result.deleted and 'on no invoice: box 1' in ' '.join(result.messages)
    assert [(b['id'], b['tracking']) for b in _waiting(order)] == [('1', '')]      # not the deleted shipment's number
    again = _do(order, 'pack', waiting=True)
    invoice = Invoice.objects.get(pk=again['invoice_id'])
    assert [b['id'] for b in _waiting(invoice)] == ['1'] and invoice.lines.get().quantity['active'] == 6
    assert _waiting(order) == [] and _refused(order, 'pack', waiting=True) == 'nothing_waiting'


def test_a_box_that_waits_goes_with_the_next_and_numbers_are_not_used_twice():
    from apps.core.services.delete import delete_record
    from apps.transactions.models import Invoice
    order, [line] = _order((_item('BOLT'), 10))
    first = _do(order, 'pack', items=[{'line_id': line.pk, 'quantity': 6}])
    delete_record(Actor.system(source='command'), 'invoice', first['invoice_id'])
    assert _refused(order, 'pack', items=[{'line_id': line.pk, 'quantity': 5}]) == 'more_than_left'
    made = _do(order, 'pack', items=[{'line_id': line.pk, 'quantity': 2}])
    invoice = Invoice.objects.get(pk=made['invoice_id'])
    assert [b['id'] for b in _waiting(invoice)] == ['1', '2'] and invoice.lines.get().quantity['active'] == 8
    line.refresh_from_db()
    assert line.quantity['remaining'] == 2


def test_full_cartons_are_made_over_every_line_of_the_item():
    """100 of an item packed 12 to a carton: 8 cartons, and 4 left for a box by hand."""
    item = _item('BOLT', weight=0.5, carton=12)
    order, [a, _nut, b] = _order((item, 30), (_item('NUT'), 5), (item, 70))
    answer = _do(order, 'pack', cartons={'item_id': item.pk, 'quantity': 100})
    boxes = _boxes(order)
    assert len(answer['boxes']) == 8 and answer['left_over'] == 4
    assert {sum(i['quantity'] for i in box['items']) for box in boxes} == {12} and boxes[0]['weight'] == 6
    assert [i['line_id'] for i in boxes[2]['items']] == [a.pk, b.pk], 'the third carton holds the last of one line'
    assert _refused(order, 'pack', cartons={'item_id': item.pk, 'quantity': 12}) == 'more_than_left'
    assert _refused(order, 'pack', cartons={'item_id': _nut.item_fk_id, 'quantity': 5}) == 'no_carton_quantity'


def test_a_weight_that_does_not_fit_its_goods_is_refused_until_it_is_confirmed():
    order, [line] = _order((_item('BOLT', weight=2), 20))
    box = {'items': [{'line_id': line.pk, 'quantity': 5}]}                    # 10 lb of goods
    assert _refused(order, 'pack', **box, weight=8) == 'weight_differs'       # one is missing
    assert _refused(order, 'pack', **box, weight=16) == 'weight_differs'      # more than goods and a carton
    _do(order, 'pack', **box, weight=11)
    _do(order, 'pack', **box, weight=8, confirm_weight=True)
    boxes = _boxes(order)
    assert [(b['weight'], b['goods_weight'], b['weight_confirmed']) for b in boxes] == [(11, 10, False), (8, 10, True)]
    assert 'confirmed' in order.comments['process'][-1]['mgs']


def test_an_item_with_no_weight_is_packed_unchecked():
    order, [a, b] = _order((_item('BOLT', weight=2), 5), (_item('NUT'), 5))
    _do(order, 'pack', items=[{'line_id': a.pk, 'quantity': 1}, {'line_id': b.pk, 'quantity': 1}], weight=90)
    assert _boxes(order)[0]['goods_weight'] == 0 and not _boxes(order)[0]['weight_confirmed']


def test_boxes_go_on_a_pallet_and_their_invoice_weighs_it_once():
    from apps.transactions.models import Invoice
    order, [line] = _order((_item('BOLT', weight=2), 20))
    for _ in range(3):
        _do(order, 'pack', items=[{'line_id': line.pk, 'quantity': 5}])
    _do(order, 'pack', pallet=['1', '2'])
    assert _refused(order, 'pack', pallet=['1']) == 'not_a_loose_box'
    invoice = Invoice.objects.get(parent_model='order', parent_id=order.pk)
    assert [b['id'] for b in _waiting(invoice)] == ['1', '2', '3', '4']
    assert invoice.shipping['weight']['gross'] == 30 and invoice.shipping['package_count'] == 3
    _do(order, 'unpack', box='4')
    assert [(b['id'], b['parent_id']) for b in _boxes(order)] == [('1', ''), ('2', ''), ('3', '')]
    invoice.refresh_from_db()
    assert invoice.lines.get().quantity['active'] == 15


def test_a_scan_finds_the_line_with_some_left_by_number_or_bar_code():
    from apps.products.models import ItemXRef
    item, other = _item('BOLT'), _item('NUT')
    ItemXRef.objects.create(item=item, source='manufacturer', external_sku='MFR-77', refs={'codes': {'upc': '012345678905'}})
    order, [a, b] = _order((item, 2), (item, 3))
    assert [_do(order, 'packing', code=c)['found'] for c in ('BOLT', 'MFR-77', '012345678905')] == [a.pk] * 3
    _do(order, 'pack', items=[{'line_id': a.pk, 'quantity': 2}])
    assert _do(order, 'packing', code='BOLT')['found'] == b.pk
    _do(order, 'pack', items=[{'line_id': b.pk, 'quantity': 3}])
    assert _refused(order, 'packing', code='BOLT') == 'fully_packed'
    assert _refused(order, 'packing', code=other.ida) == 'not_on_order'
    assert _refused(order, 'packing', code='NOPE') == 'unknown_code'


def test_an_order_form_left_open_does_not_put_old_boxes_back():
    order, [line] = _order((_item('BOLT'), 10))
    stale = {'shipping': {**order.shipping, 'packages': [], 'notes': 'Dock 4'}}
    _do(order, 'pack', items=[{'line_id': line.pk, 'quantity': 6}])
    order.refresh_from_db()
    response = _client().patch(f'/wcapi/order/{order.pk}/', {**stale, 'version': order.version}, format='json')
    assert response.status_code == 200, response.content
    assert len(_boxes(order)) == 1 and order.shipping['notes'] == 'Dock 4'


def test_the_screen_reads_its_lines_and_boxes_through_the_door_and_a_customer_does_not_pack():
    order, [line] = _order((_item('BOLT', weight=2, carton=12), 24))
    client = _client()
    packed = client.post(f'/wcapi/order/{order.pk}/pack/', {'items': [{'line_id': line.pk, 'quantity': 4}]}, format='json')
    assert packed.status_code == 200, packed.content
    seen = client.post(f'/wcapi/order/{order.pk}/packing/', {}, format='json').json()['data']['result']
    [row] = seen['lines']
    assert (row['ordered'], row['packed'], row['left'], row['weight_each'], row['carton']) == (24, 4, 20, 2, 12)
    [shipment] = seen['shipments']
    assert shipment['packages'][0]['items'][0]['quantity'] == 4 and shipment['closed'] == '' and seen['packages'] == []
    asked = _client('customer').post(f'/wcapi/order/{order.pk}/pack/', {'items': []}, format='json')
    assert asked.status_code in (403, 404)


# ── The shipped role data (found on the screen: the box was packed and the list stayed empty) ──
# The stored sets are written, not built from the schema as the seed's are, so a new leaf is in
# none of them until it is added.

MIGRATION = 'apps.core.migrations.0113_packing_leaves'
NEW = [f'shipping.packages.{leaf}' for leaf in (
    'id', 'parent_id', 'dt_packed', 'goods_weight', 'weighed', 'weight_confirmed', 'items.line_id')]


def _shipped(name, key):
    import json
    from pathlib import Path
    rows = json.loads((Path(__file__).resolve().parents[1] / name).read_text())['settings']
    return next(s for s in rows if s.get('purpose') == 'wc:model' and s.get('parent_model') == key)['config']['access']


@pytest.mark.parametrize('role', ['admin', 'warehouse'])
def test_a_packer_sees_the_box_and_sets_a_weight_on_the_shipped_role_data(role):
    from apps.core.models import Setting
    from apps.core.services import access
    for key in ('order', 'order_line', 'item', 'invoice', 'invoice_line'):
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
        packed = client.post(f'/wcapi/order/{order.pk}/pack/', {'items': [{'line_id': line.pk, 'quantity': 4}]}, format='json')
        assert packed.status_code == 200, packed.content
        seen = client.post(f'/wcapi/order/{order.pk}/packing/', {}, format='json').json()['data']['result']
        [row], [box] = seen['lines'], seen['shipments'][0]['packages']
        assert (row['packed'], row['left'], row['weight_each'], row['carton']) == (4, 20, 2, 12)
        assert (box['id'], box['goods_weight'], box['items'][0]['line_id']) == ('1', 8, line.pk)
    finally:
        access.clear_cache()


@pytest.mark.parametrize('name', ['init-bundle.json', 'settings-bundle.json'])
def test_the_shipped_sets_hold_the_leaves_of_a_box_and_the_migration_adds_them_to_a_stored_one(name):
    import importlib
    from django.apps import apps
    from apps.core.models import Setting
    from apps.core.services import access
    shipped = _shipped(name, 'order')
    assert set(NEW) <= set(shipped['sets']['all'])
    assert not set(NEW) & set(shipped['sets']['customer_view'])
    setting = Setting.objects.get(purpose='wc:model', parent_model='order')
    old = {**shipped, 'sets': {k: [leaf for leaf in v if leaf not in NEW] for k, v in shipped['sets'].items()}}
    Setting.objects.filter(pk=setting.pk).update(config={**setting.config, 'access': old})
    try:
        importlib.import_module(MIGRATION).forward(apps, None)
        assert Setting.objects.get(pk=setting.pk).config['access'] == shipped
    finally:
        access.clear_cache()


def test_the_migration_leaves_a_set_the_company_named_alone_and_says_so_once(capsys):
    """Q706 (Bill, "yes"): only a set the rule itself named takes the leaves."""
    import importlib
    from django.apps import apps
    from apps.core.models import Setting
    from apps.core.services import access
    held = ['id', 'shipping.packages.weight']
    setting = Setting.objects.get(purpose='wc:model', parent_model='order')
    Setting.objects.filter(pk=setting.pk).update(config={'access': {'roles': {}, 'sets': {
        'all': held, 'all_less_cost_margin': held, 'all_less_private': held, 'all_less_margin': ['id']}}})
    try:
        importlib.import_module(MIGRATION).forward(apps, None)
        grown = sorted([*held, *NEW])
        assert Setting.objects.get(pk=setting.pk).config['access']['sets'] == {
            'all': grown, 'all_less_cost_margin': grown, 'all_less_private': held, 'all_less_margin': ['id']}
        assert 'order: set all_less_private left as the company wrote it' in capsys.readouterr().out
        importlib.import_module(MIGRATION).forward(apps, None)
        assert 'core.0113 order' not in capsys.readouterr().out
    finally:
        access.clear_cache()


# ── A copy of a document, and a packer who is outside the company ────────────

def test_a_copy_of_a_packed_order_or_a_shipped_invoice_has_no_boxes_and_is_not_shipped():
    from apps.transactions.models import Invoice, Order
    order, [line] = _order((_item('BOLT', weight=2), 10))
    _do(order, 'pack', items=[{'line_id': line.pk, 'quantity': 6}])
    shipped = Invoice.objects.get(parent_model='order', parent_id=order.pk)
    run_command(Actor.system(source='command'), 'tracking', 'invoice', shipped.pk,
                {'carrier': 'UPS', 'freight_cost': 9, 'dt_shipped': 1790000000000})
    for model, pk in ((Order, order.pk), (Invoice, shipped.pk)):
        answer = run_command(Actor.system(source='command'), 'clone', model._meta.model_name, pk, {})
        copied = model.objects.get(pk=answer['clone_id']).shipping
        assert (copied['packages'], copied['package_count'], copied['status']) == ([], 0, ''), model
        assert not copied['dt_shipped'] and not copied['weight'].get('gross') and not copied['costs'].get('actual'), model


@pytest.mark.parametrize('role', ['customer', 'rep'])
@pytest.mark.parametrize('verb', ['pick', 'pack', 'unpack', 'packing'])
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
    answer = client.post(f'/wcapi/order/{order.pk}/pack/', {'items': [{'line_id': line.pk, 'quantity': 1}]}, format='json')
    assert answer.status_code in (403, 409) and 'Credit hold' in str(answer.content), answer.content
    assert _boxes(order) == []


def test_packing_moves_stock_by_a_pending_and_a_completed_order_has_nothing_to_pack():
    from apps.core.models import Pending
    item = _item('BOLT')
    order, [line] = _order((item, 10))
    before = Pending.objects.count()
    _do(order, 'pack', items=[{'line_id': line.pk, 'quantity': 6}])
    assert Pending.objects.count() > before
    item.refresh_from_db()
    assert item.quantity['on_hand'] == 494
    _do(order, 'complete', confirm_open_lines=1)
    assert _refused(order, 'pack', items=[{'line_id': line.pk, 'quantity': 1}]) == 'more_than_left'
