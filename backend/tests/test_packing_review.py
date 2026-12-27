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
from tests.test_packing import _boxes, _client, _do, _item, _on, _order, _pack, _refused, _refused_box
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
    answer = _client().post(f'/wcapi/order/{hours_order.pk}/pack/', {'boxes': [{'items': [{'line_id': hours.pk, 'quantity': 2}]}]}, format='json')
    status, code, message = _error(answer)
    assert (status, code) == (409, 'sold_by_the_hour') and 'To Invoice' in message
    assert _refused(hours_order, 'pack', boxes=[{'cartons': {'item_id': hours.item_fk_id, 'quantity': 2}}]) == 'sold_by_the_hour'
    assert _refused(hours_order, 'packing', code='SVC-CREEK') == 'sold_by_the_hour'
    shipped = Invoice.objects.get(pk=_pack(hours_order, (goods, 5))['invoice_id'])
    assert [l.item_fk_id for l in shipped.lines.all()] == [bolt.pk]
    assert not TimeEntry.objects.filter(invoice_line__isnull=False).exists()
    made = run_command(Actor(user=steve), 'to_invoice', 'order', hours_order.pk, {})
    assert Invoice.objects.get(pk=made['invoice_id']).lines.get().quantity['active'] == 8
    assert TimeEntry.objects.filter(status='billed').count() == 2


# ── S2-1: what we pay the carrier ────────────────────────────────────────────

def _buyer():
    return OrgBase.objects.create(company='Box Buyer', org_type='customer', is_active=True, security_level=1)


def _shipped_for(buyer, **shipping):
    order, [line] = _order((_item('BOLT'), 10))
    Order.objects.filter(pk=order.pk).update(customer_id=buyer.pk, rep_id=buyer.rep_id)
    order.refresh_from_db()
    invoice = Invoice.objects.get(pk=_pack(order, (line, 6), tracking='T1')['invoice_id'])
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
    body = {'boxes': [{'items': [{'line_id': line.pk, 'quantity': 11}]}]}
    status, code, message = _error(client.post(f'/wcapi/order/{order.pk}/pack/', body, format='json'))
    assert (status, code) == (409, 'more_than_left') and 'BOLT' in message and '10 left' in message
    assert not Invoice.objects.exists()
    invoice = Invoice.objects.get(pk=_pack(order, (line, 6))['invoice_id'])
    record = lambda **body: _error(client.post(f'/wcapi/invoice/{invoice.pk}/tracking/', body, format='json'))
    assert record(freight_cost=-1)[:2] == (400, 'not_a_quantity')
    assert record(freight_cost='ten')[:2] == (400, 'not_a_quantity')
    assert record()[:2] == (400, 'nothing_to_record')


# ── S2-3: a box's tracking number ────────────────────────────────────────────

def test_what_the_shipper_records_is_corrected_until_and_after_the_journal():
    client = _client()
    order, [line] = _order((_item('BOLT'), 10))
    made = _do(order, 'pack', boxes=[{'items': [{'line_id': line.pk, 'quantity': 2}]}] * 2)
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
    assert [b['tracking'] for b in _on(invoice)] == ['A2', ''] and invoice.shipping['status'] == 'shipped'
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
    assert _on(invoice)[0]['tracking'] == 'X'


def test_an_invoice_save_that_changes_a_box_says_it_was_not_saved():
    _order_, invoice = _shipped_for(_buyer())
    boxes = [{**_on(invoice)[0], 'tracking': 'NEW'}]
    answer = _client().patch(f'/wcapi/invoice/{invoice.pk}/', {'shipping': {**invoice.shipping, 'packages': boxes}, 'version': invoice.version}, format='json')
    assert answer.status_code == 200 and 'Not saved: shipping.packages' in str(answer.content), answer.content
    assert _on(invoice)[0]['tracking'] == 'T1'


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
        # Not shipped, or on an invoice since deleted: the order's to invoice still, and said so once.
        assert order.shipping['packages'] == []
        [note] = [c for c in order.comments['process'] if 'transactions.0078' in c.get('source', '')]
        assert '1 BOLT, 3 BOLT' in note['mgs'] and 'To Invoice' in note['mgs']
        assert 'shipping' not in order.metadata and 'shipping' not in invoice.metadata and invoice.metadata['kept'] == 1
        assert ShippingPackage(**shipped)
        _migrate()
    assert _do(order, 'packed')['lines'] == {str(line.pk): 2}
    assert _pack(order, (line, 1))['boxes'] == ['2']
    invoice.refresh_from_db()
    assert len(invoice.shipping['packages']) == 1, 'each pack makes its own invoice'


def test_a_pack_that_cannot_be_read_stops_the_migration_by_name_and_changes_nothing():
    good, [a] = _order((_item('BOLT'), 10))
    bad, [b] = _order((_item('NUT'), 10))
    _old_pack(good, {'line_id': a.pk, 'qty_packed': 2})
    _old_pack(bad, {'line_id': b.pk, 'qty_packed': 'two'})
    with pytest.raises(Exception, match=f'order {bad.pk}'):
        _migrate()
    good.refresh_from_db()
    assert not good.comments.get('process') and good.metadata['shipping']['packed_lines']


# ── S3 1 and 7, and the tests the review missed ──────────────────────────────

def test_a_box_is_a_known_kind():
    order, [line] = _order((_item('BOLT'), 10))
    assert _refused_box(order, (line, 2), type='pallet') == 'not_a_box_type'
    assert _refused_box(order, (line, 2), type='crate?') == 'not_a_box_type'
    _pack(order, (line, 2), type='tube')
    assert [b['type'] for b in _boxes(order)] == ['tube']


def test_a_login_of_another_customer_reaches_no_box(shipped_access):
    buyer = _buyer()
    other = OrgBase.objects.create(company='Someone Else', org_type='customer', is_active=True, security_level=1)
    order, invoice = _shipped_for(buyer)
    _rep, rep = rep_of(other)
    for client in (login('customer', customer=other)[1], rep):
        for model, record in (('order', order), ('invoice', invoice)):
            answer = client.get(f'/wcapi/{model}/{record.pk}/')
            assert 'BOLT' not in str(answer.content) and 'T1' not in str(answer.content), (model, answer.content)
        for verb in ('packing', 'pack'):
            assert run(client, 'order', order.pk, verb, {'box': '1'}).status_code in (403, 404), verb


# ── Packing is To Invoice with a check in front (Bill, 2026-12-26) ───────────
# Each test does the same to a plain To Invoice of the same goods and asks for the same.

def _both(quantity=6):
    """[(order, its bolt line, its invoice)]: one packed, one by To Invoice, the same goods."""
    out = []
    for packed in (True, False):
        order, [bolt, _nut] = _order((_item(f'BOLT-{packed}'), 10), (_item(f'NUT-{packed}'), 4))
        made = _pack(order, (bolt, quantity)) if packed else _do(order, 'to_invoice', lines=[{'line_id': bolt.pk, 'qty': quantity}])
        out.append((order, bolt, Invoice.objects.get(pk=made['invoice_id'])))
    assert len(_on(out[0][2])) == 1 and _on(out[1][2]) == []
    return out


def _state(order, line, invoice):
    line.refresh_from_db(); line.item_fk.refresh_from_db(); order.refresh_from_db()
    invoice = Invoice.objects.filter(pk=invoice.pk).first()
    return (line.quantity['active'], line.quantity['remaining'], line.item_fk.quantity['on_hand'], order.status,
            invoice and (invoice.status, invoice.terms, float(invoice.totals['amount']),
                         [(l.quantity['active'], l.quantity.get('staged'), l.price['unit']) for l in invoice.lines.all()]))


def test_packed_goods_leave_the_order_as_to_invoice_takes_them():
    packed, plain = _both()
    assert _state(*packed) == _state(*plain)
    assert _state(*packed)[1:3] == (4, 494)


def test_each_pack_makes_its_own_invoice_and_nothing_is_invoiced_twice():
    order, bolt, first = _both()[0]
    second = _pack(order, (bolt, 1))['invoice_id']
    rest = Invoice.objects.get(pk=_do(order, 'to_invoice')['invoice_id'])
    assert len({first.pk, second, rest.pk}) == 3 and _on(rest) == []
    billed = [l.quantity['active'] for i in Invoice.objects.filter(parent_id=order.pk) for l in i.lines.filter(item_fk=bolt.item_fk)]
    assert sorted(billed) == [1, 3, 6]
    assert _refused_box(order, (bolt, 1)) == 'more_than_left' and _refused(order, 'to_invoice') in ('nothing_to_convert', 'no_lines')


@pytest.mark.parametrize('sent,left', [({'quantity': {'active': 4}}, 4), ({'quantity': {'active': 8}}, 6), ({'_delete': True}, 0),
                                       ({'price': {'unit': 4}}, 6)])
def test_the_invoice_is_edited_as_any_other_and_its_boxes_follow(sent, left):
    client, seen, said = _client(), [], []
    for order, bolt, invoice in _both():
        answer = client.patch(f'/wcapi/invoice/{invoice.pk}/', {'lines': [{'id': invoice.lines.get().pk, '_dirty': True, **sent}]}, format='json')
        assert answer.status_code == 200, answer.content
        seen.append(_state(order, bolt, invoice)); said.append('packing record follows' in str(answer.content))
    assert seen[0] == seen[1]
    boxes = [b for i in Invoice.objects.all() for b in _on(i)]
    assert sum(i['quantity'] for b in boxes for i in b['items']) == left and len(boxes) == (1 if left else 0)
    assert said == [left < 6, False]


def test_a_lowered_line_comes_out_of_the_last_box_and_an_emptied_box_goes():
    order, [line] = _order((_item('BOLT', weight=2), 10))
    box = {'items': [{'line_id': line.pk, 'quantity': 5}], 'weight': 11}
    invoice = Invoice.objects.get(pk=_do(order, 'pack', boxes=[box, box])['invoice_id'])
    sent = {'lines': [{'id': invoice.lines.get().pk, '_dirty': True, 'quantity': {'active': 5}}]}
    client = _client()
    assert client.patch(f'/wcapi/invoice/{invoice.pk}/', sent, format='json').status_code == 200
    assert [(b['id'], b['weight'], b['weighed']) for b in _on(invoice)] == [('1', 11, True)]
    sent['lines'][0]['quantity'] = {'active': 3}
    assert client.patch(f'/wcapi/invoice/{invoice.pk}/', sent, format='json').status_code == 200
    [left] = _on(invoice)
    assert (left['items'][0]['quantity'], left['weight'], left['weighed']) == (3, 6, False), 'it was weighed with five in it'
    assert invoice.shipping['weight']['gross'] == 6


def test_a_deleted_invoice_takes_its_boxes_and_the_goods_are_the_orders_again():
    from apps.core.services.delete import delete_record
    seen = []
    for order, bolt, invoice in _both():
        assert delete_record(Actor.system(source='command'), 'invoice', invoice.pk).deleted
        seen.append(_state(order, bolt, invoice))
        assert _boxes(order) == [] and Order.objects.get(pk=order.pk).shipping['packages'] == []
        assert _pack(order, (bolt, 10))['boxes'] == ['1']
    assert seen[0] == seen[1] and seen[0][1:3] == (10, 500)


@pytest.mark.parametrize('how', ['journal', 'payment', 'lock', 'shipped'])
def test_an_invoice_that_is_closed_refuses_what_any_other_does(how):
    from apps.core.models import Pending
    from apps.transactions.services.cash.cash_pending import CASH_PURPOSE
    client, seen = _client(), []
    for order, bolt, invoice in _both():
        if how == 'journal':
            Invoice.objects.filter(pk=invoice.pk).update(dt_journaled=1790000000000)
        elif how == 'payment':
            Pending.objects.create(purpose=CASH_PURPOSE, dt_processed=1790000000000,
                                   changes={'state': 'applied', 'invoice_id': invoice.pk, 'amount': '5.00', 'kind': 'cash'})
        elif how == 'lock':
            result(run(client, 'invoice', invoice.pk, 'lock', {'reason': 'Audit'}))
        else:
            run_command(Actor.system(source='command'), 'tracking', 'invoice', invoice.pk, {'dt_shipped': 1790000000000})
        edit = client.patch(f'/wcapi/invoice/{invoice.pk}/', {'lines': [{'id': invoice.lines.get().pk, '_dirty': True, 'quantity': {'active': 5}}]}, format='json')
        gone = client.delete(f'/wcapi/invoice/{invoice.pk}/')
        seen.append((edit.status_code, gone.status_code))
        assert Invoice.objects.get(pk=_pack(order, (bolt, 2))['invoice_id']).pk != invoice.pk
    assert seen[0] == seen[1]


def test_an_order_to_invoice_refuses_is_refused_the_same_way_packed():
    client, seen = _client(), []
    for body, verb in (({'boxes': None}, 'pack'), ({}, 'to_invoice')):
        order, [line] = _order((_item(f'BOLT-{verb}'), 10))
        Order.objects.filter(pk=order.pk).update(terms='')
        if verb == 'pack':
            body = {'boxes': [{'items': [{'line_id': line.pk, 'quantity': 1}]}]}
        seen.append(_error(run(client, 'order', order.pk, verb, body)))
    assert seen[0] == seen[1] and seen[0][:2] == (409, 'incomplete_document')


@pytest.mark.parametrize('role', ['admin', 'warehouse', 'agent', 'accounting', 'rep', 'customer', 'vendor'])
def test_who_may_pack_is_who_may_invoice_the_order(shipped_access, role):
    order, [line] = _order((_item('BOLT'), 10))
    buyer = OrgBase.objects.get(company='Bench Buyer')
    client = rep_of(buyer)[1] if role == 'rep' else login(role, customer=buyer)[1] if role == 'customer' else login(role)[1]
    Order.objects.filter(pk=order.pk).update(rep_id=OrgBase.objects.get(pk=buyer.pk).rep_id)
    plain = run(client, 'order', order.pk, 'to_invoice', {'lines': [{'line_id': line.pk, 'qty': 1}]})
    packed = run(client, 'order', order.pk, 'pack', {'boxes': [{'items': [{'line_id': line.pk, 'quantity': 1}]}]})
    assert packed.status_code == plain.status_code, (role, plain.content, packed.content)
    assert (packed.status_code == 200) is (role not in ('rep', 'customer', 'vendor')), role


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
