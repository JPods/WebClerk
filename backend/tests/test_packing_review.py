"""What the independent review of packing found (2026-12-26): hours in a box, the carrier's bill shown to
a rep, refusals that arrived as "Server error", a tracking number nobody could correct, packs recorded
the old way, and boxes that could be lost."""
import importlib
from decimal import Decimal

import pytest

from apps.core.services import access
from apps.core.services.door import Actor
from apps.core.services.verbs import run_command
from apps.orgs.models import OrgBase
from apps.transactions.models import Invoice, Order, TimeEntry
from common.schemas.transaction_envelopes import ShippingPackage
from tests.command_roles import login, rep_of, result, run, shipped_access  # noqa: F401
from tests.test_packing import _boxes, _client, _do, _item, _order, _refused, _waiting
from tests.test_time_billing import _apply, _week_on, hours_order  # noqa: F401
from tests.test_time_entry import _approve, new_york, steve, task  # noqa: F401

pytestmark = pytest.mark.django_db

PACKED = 'apps.transactions.migrations.0078_packed_lines_into_boxes'
FREIGHT = 'apps.core.migrations.0114_what_we_pay_a_carrier_is_a_cost'


def _error(response):
    return response.status_code, response.json()['error']['code'], response.json()['message']


# ── S1-1: hours are not packed ───────────────────────────────────────────────

def test_hours_are_not_packed_and_stay_for_to_invoice(steve, hours_order):
    from apps.transactions.models import OrderLine
    hours, bolt = hours_order.lines.get(), _item('BOLT')
    goods = OrderLine.objects.create(order=hours_order, line_number=20, line_type='product', item_fk=bolt, item={'item_id': bolt.pk, 'ida_item': 'BOLT'},
                                     quantity={'active': 5}, price={'unit': 5, 'precision': 2})
    _approve(steve, _week_on(steve, hours, [6, 2]))
    _apply(hours_order)
    assert [l['line_id'] for l in _do(hours_order, 'packing')['lines']] == [goods.pk]
    assert [l['line_id'] for l in _do(hours_order, 'pick')['lines']] == [goods.pk]
    answer = _client().post(f'/wcapi/order/{hours_order.pk}/pack/', {'items': [{'line_id': hours.pk, 'quantity': 2}]}, format='json')
    status, code, message = _error(answer)
    assert (status, code) == (409, 'sold_by_the_hour') and 'To Invoice' in message
    assert _refused(hours_order, 'pack', cartons={'item_id': hours.item_fk_id, 'quantity': 2}) == 'sold_by_the_hour'
    assert _refused(hours_order, 'packing', code='SVC-CREEK') == 'sold_by_the_hour'
    shipped = Invoice.objects.get(pk=_do(hours_order, 'pack', items=[{'line_id': goods.pk, 'quantity': 5}])['invoice_id'])
    assert [l.item_fk_id for l in shipped.lines.all()] == [bolt.pk]
    assert not TimeEntry.objects.filter(invoice_line__isnull=False).exists()
    made = run_command(Actor(user=steve), 'to_invoice', 'order', hours_order.pk, {})
    assert Invoice.objects.get(pk=made['invoice_id']).lines.get().quantity['active'] == 8
    assert TimeEntry.objects.filter(status='billed').count() == 2


def test_a_box_that_already_holds_hours_is_not_invoiced(steve, hours_order):
    """A box from before hours were refused, or of an item since changed to one sold by the hour."""
    line = hours_order.lines.get()
    _approve(steve, _week_on(steve, line, [6, 2]))
    _apply(hours_order)
    Order.objects.filter(pk=hours_order.pk).update(shipping={**hours_order.shipping, 'packages': [
        {'id': '1', 'type': 'box', 'items': [{'line_id': line.pk, 'quantity': 2}]}]})
    status, code, message = _error(_client().post(f'/wcapi/order/{hours_order.pk}/pack/', {'waiting': True}, format='json'))
    assert (status, code) == (409, 'sold_by_the_hour') and 'Undo box 1' in message
    assert not Invoice.objects.exists() and not TimeEntry.objects.filter(status='billed').exists()


# ── S2-1: what we pay the carrier ────────────────────────────────────────────

def _buyer():
    return OrgBase.objects.create(company='Box Buyer', org_type='customer', is_active=True, security_level=1)


def _shipped_for(buyer, **shipping):
    order, [line] = _order((_item('BOLT'), 10))
    Order.objects.filter(pk=order.pk).update(customer_id=buyer.pk, rep_id=buyer.rep_id)
    order.refresh_from_db()
    invoice = Invoice.objects.get(pk=_do(order, 'pack', items=[{'line_id': line.pk, 'quantity': 6}], tracking='T1')['invoice_id'])
    run_command(Actor.system(source='command'), 'tracking', 'invoice', invoice.pk, {'carrier': 'UPS', **shipping})
    Invoice.objects.filter(pk=invoice.pk).update(security_level=1)
    return order, invoice


def _shipping_seen(client, invoice):
    answer = client.get(f'/wcapi/invoice/{invoice.pk}/')
    assert answer.status_code == 200, answer.content
    assert str(invoice.pk) in str(answer.json()), 'the invoice itself is read'
    return answer.json(), str(answer.content)


def test_a_rep_reads_the_boxes_of_a_shipped_invoice_and_not_what_we_paid_the_carrier(shipped_access):
    buyer = _buyer()
    _rep, rep = rep_of(buyer)
    _order_, invoice = _shipped_for(buyer, freight_cost=4242.42)
    _data, text = _shipping_seen(rep, invoice)
    assert '4242.42' not in text and 'T1' in text
    for role in ('accounting', 'agent'):                                     # Q670: an agent reads cost as staff does
        assert '4242.42' in _shipping_seen(login(role)[1], invoice)[1], role


def test_no_role_held_from_cost_reaches_what_a_carrier_charges_us(shipped_access):
    held = {f'shipping.{under}costs.{leaf}' for under in ('', 'packages.')
            for leaf in ('actual', 'estimated', 'freight', 'fuel_surcharge', 'insurance', 'handling')}
    assert {access.figure_kind(leaf) for leaf in held} == {'cost'}
    assert access.figure_kind('shipping.costs.customer') is None
    for model in ('order', 'invoice', 'quote'):
        acc = shipped_access[model]
        for role, block in acc['roles'].items():
            if 'cost' in access.figures_held_from(role, model):
                for kind in ('view', 'edit'):
                    reached = {leaf for p in block.get(kind) or [] for leaf in (acc['sets'].get(p[1:], []) if p.startswith('@') else [p])}
                    assert not reached & held, (model, role, kind)
        assert held <= set(acc['sets']['all']) and 'shipping.costs.customer' in acc['sets']['all_less_cost_margin']


def test_a_stored_definition_already_narrowed_loses_the_carriers_cost_and_a_companys_own_set_does_not(capsys):
    from django.apps import apps
    from apps.core.models import Setting
    from apps.core.models.log import Log
    leaf, kept = 'shipping.costs.actual', 'shipping.costs.customer'
    setting = Setting.objects.get(purpose='wc:model', parent_model='invoice')
    held = ['id', leaf, kept]
    Setting.objects.filter(pk=setting.pk).update(config={'access': {
        'sets': {'all': held, 'all_less_cost_margin': held, 'all_less_private': held, 'outside': held},
        'roles': {'admin': {'view': ['@all']}, 'rep': {'view': ['@all_less_cost_margin'], 'edit': [leaf, 'id']},
                  'customer': {'view': ['@outside']}, 'sales': {'view': ['@all_less_private']}}}})
    try:
        for _ in range(2):
            importlib.import_module(FREIGHT).forward(apps, None)
            acc = Setting.objects.get(pk=setting.pk).config['access']
            assert acc['sets'] == {'all': held, 'all_less_cost_margin': ['id', kept], 'all_less_private': held, 'outside': ['id', kept]}
            assert acc['roles']['rep'] == {'view': ['@all_less_cost_margin'], 'edit': ['id']}
        assert capsys.readouterr().out.count('core.0114 invoice: rep loses') == 1
        assert Log.objects.filter(action='access_narrowed', record_id=setting.pk).count() == 1
    finally:
        access.clear_cache()


# ── S2-2: a refusal says what to do ──────────────────────────────────────────

def test_a_refusal_at_the_bench_says_what_to_do_and_changes_nothing():
    client = _client()
    order, [line] = _order((_item('BOLT'), 10))
    ask = lambda **body: _error(client.post(f'/wcapi/order/{order.pk}/pack/', body, format='json'))
    assert ask(waiting=True)[:2] == (409, 'nothing_waiting')
    invoice = Invoice.objects.get(pk=_do(order, 'pack', items=[{'line_id': line.pk, 'quantity': 6}])['invoice_id'])
    record = lambda **body: _error(client.post(f'/wcapi/invoice/{invoice.pk}/tracking/', body, format='json'))
    assert record(freight_cost=-1)[:2] == (400, 'not_a_quantity')
    assert record(freight_cost='ten')[:2] == (400, 'not_a_quantity')
    assert record()[:2] == (400, 'nothing_to_record')
    from apps.core.services.delete import delete_record
    delete_record(Actor.system(source='command'), 'invoice', invoice.pk)
    type(line).objects.filter(pk=line.pk).update(quantity={'active': 4, 'remaining': 4})
    status, code, message = ask(waiting=True)
    assert (status, code) == (409, 'more_than_left') and 'BOLT' in message and 'Undo' in message
    assert not Invoice.objects.exists() and len(_waiting(order)) == 1


# ── S2-3: a box's tracking number ────────────────────────────────────────────

def test_what_the_shipper_records_is_corrected_until_and_after_the_journal():
    client = _client()
    order, [line] = _order((_item('BOLT'), 10))
    for _ in range(2):
        made = _do(order, 'pack', items=[{'line_id': line.pk, 'quantity': 2}])
    invoice = Invoice.objects.get(pk=made['invoice_id'])
    track = lambda **body: client.post(f'/wcapi/invoice/{invoice.pk}/tracking/', body, format='json')
    result(track(box='1', tracking=' A1 '))
    result(track(carrier='UPS', dt_shipped=1790000000000, freight_cost=4242.42))
    assert _error(track(box='7', tracking='X'))[:2] == (404, 'no_such_box')
    assert _error(track(box='1'))[:2] == (400, 'tracking_required')
    [seen] = client.post(f'/wcapi/order/{order.pk}/packing/', {}, format='json').json()['data']['result']['shipments']
    assert (seen['invoice_id'], [b['tracking'] for b in seen['packages']], seen['carrier'], seen['dt_shipped']) == (
        invoice.pk, ['A1', ''], 'UPS', 1790000000000)
    Invoice.objects.filter(pk=invoice.pk).update(dt_journaled=1790000000000)   # the journal locks totals, not this
    result(track(box='1', tracking='A2'))
    assert [b['tracking'] for b in _waiting(invoice)] == ['A2', ''] and invoice.shipping['status'] == 'shipped'
    assert invoice.shipping['costs']['actual'] == 4242.42
    note = invoice.comments['process'][-1]['mgs']
    assert 'A1' in note and 'A2' in note and '4242' not in str(invoice.comments), 'a rep may read the note'


def test_a_locked_invoice_keeps_its_tracking_and_a_rep_or_customer_changes_none(shipped_access):
    buyer = _buyer()
    _rep, rep = rep_of(buyer)
    _order_, invoice = _shipped_for(buyer)
    body = {'box': '1', 'tracking': 'X'}
    for client in (rep, login('customer', customer=buyer)[1]):
        assert _error(run(client, 'invoice', invoice.pk, 'tracking', body))[:2] == (403, 'command_not_permitted')
    result(run(login('warehouse')[1], 'invoice', invoice.pk, 'tracking', body))
    result(run(_client(), 'invoice', invoice.pk, 'lock', {'reason': 'Audit'}))
    assert 'Audit' in str(run(login('warehouse')[1], 'invoice', invoice.pk, 'tracking', {**body, 'tracking': 'Y'}).content)
    assert _waiting(invoice)[0]['tracking'] == 'X'


def test_an_invoice_save_that_changes_a_box_says_it_was_not_saved():
    _order_, invoice = _shipped_for(_buyer())
    boxes = [{**_waiting(invoice)[0], 'tracking': 'NEW'}]
    answer = _client().patch(f'/wcapi/invoice/{invoice.pk}/', {'shipping': {**invoice.shipping, 'packages': boxes}, 'version': invoice.version}, format='json')
    assert answer.status_code == 200 and 'Not saved: shipping.packages' in str(answer.content), answer.content
    assert _waiting(invoice)[0]['tracking'] == 'T1'


# ── S2-4: packs recorded the old way ─────────────────────────────────────────

def _old_pack(order, *rows, shipments=()):
    Order.objects.filter(pk=order.pk).update(metadata={**(order.metadata or {}), 'shipping': {
        'packed_lines': list(rows), 'shipments': list(shipments)}})


def _migrate():
    from django.apps import apps
    importlib.import_module(PACKED).forward(apps, None)


def test_old_packs_become_boxes_where_they_belong_and_the_slip_prints_them():
    order, [line] = _order((_item('BOLT'), 10))
    invoice = Invoice.objects.create(parent_model='order', parent_id=order.pk, metadata={'kept': 1, 'shipping': {
        'carrier': 'UPS', 'tracking_number': 'T1', 'ship_date': '2026-11-02', 'freight_cost': 9.5, 'dt_shipped': 1793000000000}})
    row = {'line_id': line.pk, 'qty_packed': 2, 'tracking_number': '', 'carrier': '', 'weight': None, 'dt_packed': 1792000000000}
    _old_pack(order, {**row, 'invoice_id': invoice.pk}, {**row, 'qty_packed': 1, 'invoice_id': invoice.pk + 999, 'tracking_number': 'GONE'},
              {**row, 'qty_packed': 3, 'weight': 7}, shipments=[{'invoice_id': invoice.pk}])
    _migrate()
    for _ in range(2):
        order.refresh_from_db(); invoice.refresh_from_db()
        [shipped] = invoice.shipping['packages']
        assert (shipped['tracking'], shipped['items'][0]['line_id'], shipped['items'][0]['quantity']) == ('T1', line.pk, 2)
        assert (invoice.shipping['status'], invoice.shipping['carrier'], invoice.shipping['costs']['actual'], invoice.shipping['dt_shipped'],
                invoice.shipping['package_count']) == ('shipped', 'UPS', 9.5, 1793000000000, 1)
        assert '2026-11-02' in invoice.shipping['notes']
        # Shipped on an invoice since deleted: still packed, and that shipment's number is gone.
        assert sorted((b['items'][0]['quantity'], b['tracking'], b['weight']) for b in order.shipping['packages']) == [(1, '', 0), (3, '', 7)]
        assert len({b['id'] for b in [shipped, *order.shipping['packages']]}) == 3
        assert 'shipping' not in order.metadata and 'shipping' not in invoice.metadata and invoice.metadata['kept'] == 1
        assert all(ShippingPackage(**b) for b in [*invoice.shipping['packages'], *order.shipping['packages']])
        _migrate()
    assert _do(order, 'packed')['lines'] == {str(line.pk): 4}
    assert _do(order, 'pack', items=[{'line_id': line.pk, 'quantity': 1}])['boxes'] == ['4']
    invoice.refresh_from_db()
    assert len(invoice.shipping['packages']) == 1, 'a shipment that left takes no more boxes'


def test_a_pack_that_cannot_be_read_stops_the_migration_by_name_and_changes_nothing():
    good, [a] = _order((_item('BOLT'), 10))
    bad, [b] = _order((_item('NUT'), 10))
    _old_pack(good, {'line_id': a.pk, 'qty_packed': 2})
    _old_pack(bad, {'line_id': b.pk, 'qty_packed': 'two'})
    with pytest.raises(Exception, match=f'order {bad.pk}'):
        _migrate()
    good.refresh_from_db()
    assert good.shipping['packages'] == [] and good.metadata['shipping']['packed_lines']


# ── S3 1 and 7, and the tests the review missed ──────────────────────────────

def test_a_box_is_a_known_kind_and_undoing_another_leaves_it():
    order, [line] = _order((_item('BOLT'), 10))
    goods = [{'line_id': line.pk, 'quantity': 2}]
    assert _refused(order, 'pack', items=goods, type='pallet') == 'not_a_box_type'
    assert _refused(order, 'pack', items=goods, type='crate?') == 'not_a_box_type'
    _do(order, 'pack', items=goods, type='tube')
    _do(order, 'pack', items=goods)
    invoice = Invoice.objects.get()
    kept = {**_waiting(invoice)[0], 'type': 'pallet'}                 # goods typed as a pallet before this rule
    Invoice.objects.filter(pk=invoice.pk).update(shipping={**invoice.shipping, 'packages': [kept, _waiting(invoice)[1]]})
    _do(order, 'unpack', box='2')
    assert [b['id'] for b in _boxes(order)] == ['1']


def test_the_invoice_stays_when_its_boxes_cannot_go_back(monkeypatch):
    from apps.core.services.delete import delete_record
    from apps.core.services.door import Refused
    from apps.transactions.services.fulfillment import fulfillment_pack
    order, invoice = _shipped_for(_buyer())

    def broken(*_a, **_k):
        raise RuntimeError('no room on the order')
    monkeypatch.setattr(fulfillment_pack, 'keep_boxes', broken)
    with pytest.raises(Refused):
        delete_record(Actor.system(source='command'), 'invoice', invoice.pk)
    assert Invoice.objects.filter(pk=invoice.pk).exists() and len(_waiting(invoice)) == 1


def test_deleting_the_shipment_puts_its_stock_back_as_well_as_its_boxes():
    from apps.core.services.delete import delete_record
    order, invoice = _shipped_for(_buyer())
    [line] = order.lines.all()
    item = line.item_fk
    item.refresh_from_db()
    assert item.quantity['on_hand'] == 494
    delete_record(Actor.system(source='command'), 'invoice', invoice.pk)
    item.refresh_from_db(); line.refresh_from_db()
    assert item.quantity['on_hand'] == 500 and line.quantity['remaining'] == 10 and len(_waiting(order)) == 1


def test_a_login_of_another_customer_reaches_no_box(shipped_access):
    buyer = _buyer()
    other = OrgBase.objects.create(company='Someone Else', org_type='customer', is_active=True, security_level=1)
    order, invoice = _shipped_for(buyer)
    _rep, rep = rep_of(other)
    for client in (login('customer', customer=other)[1], rep):
        for model, record in (('order', order), ('invoice', invoice)):
            answer = client.get(f'/wcapi/{model}/{record.pk}/')
            assert 'BOLT' not in str(answer.content) and 'T1' not in str(answer.content), (model, answer.content)
        for verb in ('packing', 'pack', 'unpack'):
            assert run(client, 'order', order.pk, verb, {'box': '1'}).status_code in (403, 404), verb


# ── Q727: closing a box invoices it ──────────────────────────────────────────

def _packed():
    order, lines = _order((_item('BOLT'), 10), (_item('NUT'), 4))
    Order.objects.filter(pk=order.pk).update(customer_id=_buyer().pk, terms='N30')
    order.refresh_from_db()
    return order, lines


def _invoiced(invoice):
    return {l.item['ida_item']: l.quantity['active'] for l in invoice.lines.all()}


def _paid(invoice):
    from apps.core.models import Pending
    from apps.transactions.services.cash.cash_pending import CASH_PURPOSE
    Pending.objects.create(purpose=CASH_PURPOSE, dt_processed=1790000000000,
                           changes={'state': 'applied', 'invoice_id': invoice.pk, 'amount': '5.00', 'kind': 'cash'})


def test_boxes_extend_one_invoice_and_an_undone_box_comes_off_it():
    order, [bolt, nut] = _packed()
    first = _do(order, 'pack', items=[{'line_id': bolt.pk, 'quantity': 6}])
    second = _do(order, 'pack', items=[{'line_id': bolt.pk, 'quantity': 3}, {'line_id': nut.pk, 'quantity': 4}])
    assert first['invoice_id'] == second['invoice_id']
    invoice = Invoice.objects.get()
    assert _invoiced(invoice) == {'BOLT': 9, 'NUT': 4}
    assert float(invoice.totals['amount']) == 65                              # 13 at the order's 5
    _do(order, 'unpack', box='2')
    invoice.refresh_from_db(); bolt.refresh_from_db(); nut.refresh_from_db()
    assert _invoiced(invoice) == {'BOLT': 6} and float(invoice.totals['amount']) == 30
    assert (bolt.quantity['remaining'], nut.quantity['remaining']) == (4, 4)
    _do(order, 'unpack', box='1', line_id=bolt.pk, quantity=1)
    assert _invoiced(invoice) == {'BOLT': 5}
    gone = _do(order, 'unpack', box='1')
    bolt.refresh_from_db()
    assert gone['invoice_id'] is None and not Invoice.objects.exists()
    assert bolt.quantity['remaining'] == 10 and _boxes(order) == []


def test_cartons_made_in_one_step_make_one_invoice():
    item = _item('BOLT', carton=12)
    order, _lines = _order((item, 100))
    made = _do(order, 'pack', cartons={'item_id': item.pk, 'quantity': 100})
    assert len(made['boxes']) == 8 and _invoiced(Invoice.objects.get()) == {'BOLT': 96}


@pytest.mark.parametrize('why,word', [('journal', 'journalized'), ('payment', 'payment'), ('lock', 'locked')])
def test_a_closed_invoice_keeps_its_boxes_and_the_next_box_starts_another(why, word):
    order, [bolt, _nut] = _packed()
    first = Invoice.objects.get(pk=_do(order, 'pack', items=[{'line_id': bolt.pk, 'quantity': 6}])['invoice_id'])
    if why == 'journal':
        Invoice.objects.filter(pk=first.pk).update(dt_journaled=1790000000000)
    elif why == 'payment':
        _paid(first)
    else:
        result(run(_client(), 'invoice', first.pk, 'lock', {'reason': 'Audit'}))
    with pytest.raises(Exception, match=word) as refused:
        _do(order, 'unpack', box='1')
    assert refused.value.code == 'box_invoiced'
    second = Invoice.objects.get(pk=_do(order, 'pack', items=[{'line_id': bolt.pk, 'quantity': 2}])['invoice_id'])
    assert second.pk != first.pk and (_invoiced(first), _invoiced(second)) == ({'BOLT': 6}, {'BOLT': 2})


def test_a_shipment_that_left_takes_no_more_boxes_and_its_box_can_still_be_undone():
    order, [bolt, _nut] = _packed()
    first = _do(order, 'pack', items=[{'line_id': bolt.pk, 'quantity': 6}])
    run_command(Actor.system(source='command'), 'tracking', 'invoice', first['invoice_id'], {'dt_shipped': 1790000000000})
    assert _do(order, 'pack', items=[{'line_id': bolt.pk, 'quantity': 2}])['invoice_id'] != first['invoice_id']
    _do(order, 'unpack', box='1')
    assert not Invoice.objects.filter(pk=first['invoice_id']).exists()


def test_a_packer_whose_role_deletes_no_invoice_undoes_a_box(shipped_access):
    order, [bolt, _nut] = _packed()
    Order.objects.filter(pk=order.pk).update(security_level=1)
    client = login('warehouse')[1]
    assert shipped_access['invoice']['roles']['warehouse']['delete'] is False
    for quantity in (2, 3):
        result(run(client, 'order', order.pk, 'pack', {'items': [{'line_id': bolt.pk, 'quantity': quantity}]}))
    assert _invoiced(Invoice.objects.get()) == {'BOLT': 5}
    for box in ('1', '2'):
        result(run(client, 'order', order.pk, 'unpack', {'box': box}))
    assert not Invoice.objects.exists()


def test_the_invoice_is_not_edited_away_from_its_boxes():
    order, [bolt, _nut] = _packed()
    invoice = Invoice.objects.get(pk=_do(order, 'pack', items=[{'line_id': bolt.pk, 'quantity': 6}])['invoice_id'])
    line = invoice.lines.get()
    client = _client()
    save = lambda sent: client.patch(f'/wcapi/invoice/{invoice.pk}/', {'lines': [{'id': line.pk, '_dirty': True, **sent}]}, format='json')
    for sent in ({'quantity': {'active': 7}}, {'_delete': True}):
        status, code, message = _error(save(sent))
        assert (status, code) == (409, 'boxed_quantity') and 'Box 1' in message
    assert save({'price': {'unit': 4}}).status_code == 200
    assert _invoiced(invoice) == {'BOLT': 6}


def test_to_invoice_takes_what_is_in_no_box():
    order, [bolt, _nut] = _packed()
    packed = _do(order, 'pack', items=[{'line_id': bolt.pk, 'quantity': 6}])
    rest = Invoice.objects.get(pk=_do(order, 'to_invoice')['invoice_id'])
    assert rest.pk != packed['invoice_id'] and _invoiced(rest) == {'BOLT': 4, 'NUT': 4}
    assert _waiting(rest) == [] and sum(_invoiced(i)['BOLT'] for i in Invoice.objects.all()) == 10


def test_to_invoice_is_refused_while_a_box_is_on_no_invoice():
    from apps.core.services.delete import delete_record
    order, [bolt, _nut] = _packed()
    packed = _do(order, 'pack', items=[{'line_id': bolt.pk, 'quantity': 6}])
    delete_record(Actor.system(source='command'), 'invoice', packed['invoice_id'])
    status, code, message = _error(run(_client(), 'order', order.pk, 'to_invoice'))
    assert (status, code) == (409, 'boxes_waiting') and 'Box 1' in message and 'Pack' in message
    assert not Invoice.objects.exists()


def test_an_installation_with_its_reports_gets_the_packing_documents_once():
    from django.apps import apps
    from apps.core.models import Report
    from tests.shipped_reports import report
    run_it = lambda: importlib.import_module('apps.core.migrations.0115_packing_documents_report').forward(apps, None)
    Report.objects.all().delete()
    run_it()
    assert not Report.objects.exists(), 'a new installation is given it by its package'
    Report.objects.create(ida='SOME-REPORT', name='Some report', target_model='order')
    run_it(); run_it()
    row, shipped = Report.objects.get(ida='RPT-INVOICE-PACKING'), report('RPT-INVOICE-PACKING')
    assert (row.config, row.target_model, row.category, str(row.uuid)) == (
        shipped['config'], 'invoice', shipped['category'], shipped['uuid'])
