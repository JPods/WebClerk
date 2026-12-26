"""order~complete with open lines: refused with what completing would do; confirmed, each open line
is cut to what was invoiced, through the save door like a person's own edit of the quantity
(Bill, 2026-11-30: "I invoiced 1 unit. So there are 5 active, 4 remaining. After order~complete it
should be 1 active, 0 remaining", "and quantity.cancel = 4"). This replaces his 2026-11-29 ruling
that active is unchanged."""
from unittest import mock

import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.models.action import Action
from apps.core.models.log import Log

pytestmark = pytest.mark.django_db


@pytest.fixture
def order():
    from apps.orgs.models import Customer
    from apps.products.models import Item
    from apps.transactions.models import Order, OrderLine, Purchase
    customer = Customer.objects.create(company='Open Lines Co')
    widget = Item.objects.create(name='Widget', ida='W-1', quantity={'on_hand': 100, 'on_so': 0, 'allocated': 0})
    gadget = Item.objects.create(name='Gadget', ida='G-1', quantity={'on_hand': 100, 'on_so': 0, 'allocated': 0})
    order = Order.objects.create(customer_id=customer.pk, security_level=1, status='released')
    one = OrderLine.objects.create(order=order, line_number=1, item={'item_id': widget.pk, 'ida': 'W-1'},
                                   quantity={'active': 5}, price={'unit': 10.0, 'precision': 2})
    two = OrderLine.objects.create(order=order, line_number=2, item={'item_id': gadget.pk, 'ida': 'G-1'},
                                   quantity={'active': 3}, price={'unit': 4.0, 'precision': 2})
    OrderLine.objects.create(order=order, line_number=3, item={'item_id': gadget.pk, 'ida': 'G-1'},
                             quantity={'active': 2, 'is_complete': True}, price={'unit': 4.0, 'precision': 2})
    backorder = Action.objects.create(project_ida='backorders', status='open', action={'en': 'Backorder: 5'},
                                      metadata={'order_line_id': one.pk, 'qty_backordered': 5, 'qty_fulfilled': 0})
    order.metadata = {**(order.metadata or {}), 'shipping': {'packed_lines': [{'line_id': two.pk, 'qty_packed': 3}]}}
    order.save(update_fields=['metadata'])
    po = Purchase.objects.create(parent_model='order', parent_id=order.pk, status='released', security_level=1)
    widget.refresh_from_db(); gadget.refresh_from_db()
    return order, one, two, widget, gadget, backorder, po


def _client(role='admin'):
    user = Contact.objects.create(email=f'{role}-{Contact.objects.count()}@example.com', role=role)
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _complete(client, order, **payload):
    return client.post(f'/wcapi/order/{order.pk}/complete/', payload, format='json')


def test_with_open_lines_it_refuses_and_says_what_completing_does(order):
    o, one, two, widget, gadget, backorder, po = order
    response = _complete(_client(), o)
    assert response.status_code == 409, response.content
    body = response.json()
    assert body['error']['code'] == 'open_lines'
    found = body['error']
    assert found['open_line_count'] == 2 and [l['line_id'] for l in found['open_lines']] == [one.pk, two.pk]
    assert found['open_lines'][0]['backorders'] == [{'id': backorder.pk, 'qty_remaining': 5.0}]
    assert found['packed_not_shipped'][0]['line_id'] == two.pk and found['packed_not_shipped'][0]['packed'] == 3
    assert found['value'] == 62.0 and 'becomes the invoiced quantity' in found['completing_does']
    assert found['made_from_left_open'] == [{'model': 'purchase', 'id': po.pk, 'ida': po.ida, 'status': 'released'}]
    o.refresh_from_db()
    assert o.status == 'released'


def test_a_wrong_count_is_refused(order):
    o = order[0]
    response = _complete(_client(), o, confirm_open_lines=1)
    assert response.status_code == 409 and response.json()['error']['code'] == 'count_changed'


def test_confirmed_it_cuts_each_line_to_what_was_invoiced_and_nothing_else_changes(order):
    o, one, two, widget, gadget, backorder, po = order
    before = {i.pk: dict(i.quantity) for i in (widget, gadget)}
    with mock.patch('apps.transactions.behaviours.OrderBehaviour.before_complete', create=True) as hook_before, \
         mock.patch('apps.transactions.behaviours.OrderBehaviour.after_complete', create=True) as hook_after:
        response = _complete(_client(), o, confirm_open_lines=2)
    assert response.status_code == 200, response.content
    assert hook_before.call_count == 1 and hook_after.call_count == 1
    for line, active in ((one, 5.0), (two, 3.0)):
        line.refresh_from_db()
        q = line.quantity                              # nothing was invoiced: all of it is canceled
        assert q['active'] == 0 and q['cancel'] == active and q['staged'] == active
        assert q['remaining'] == 0 and q['is_complete']
    widget.refresh_from_db(); gadget.refresh_from_db(); o.refresh_from_db(); backorder.refresh_from_db(); po.refresh_from_db()
    assert widget.quantity['on_so'] == before[widget.pk]['on_so'] - 5
    assert gadget.quantity['on_so'] == before[gadget.pk]['on_so'] - 3
    for item in (widget, gadget):                      # nothing else moved
        assert {k: v for k, v in item.quantity.items() if k != 'on_so'} == \
            {k: v for k, v in before[item.pk].items() if k != 'on_so'}
    assert o.status == 'complete' and backorder.status == 'canceled' and po.status == 'released'   # nothing left dangling
    assert backorder.comments['process'][-1]['mgs'].startswith('order~complete')
    assert o.comments['process'][-1]['mgs'].startswith('order~complete: 2 open line(s)')
    assert 'closed' not in (o.metadata or {})
    assert Log.objects.filter(purpose='audit', model_name__iexact='order', record_id=o.pk).exists()
    # The report: what each line was before, returned and kept in the Log (Bill, 2026-11-29).
    report = response.json()['data']['result']['report']
    assert [(l['active_before'], l['active'], l['cancel'], l['remaining']) for l in report['lines']] == \
        [(5.0, 0.0, 5.0, 0), (3.0, 0.0, 3.0, 0)]
    assert report['ida'] == o.ida and report['by'] and report['value'] > 0
    kept = Log.objects.get(purpose='audit', action='order~complete', record_id=o.pk)
    assert kept.config['details']['lines'] == report['lines'] and kept.user_id


# ── the proof Bill's rule needs: the command is the person's own edit ────

def _part_invoiced_order(tag):
    """An order of 5 with 2 in stock, made into an invoice the real way: 2 invoiced, 3 remaining."""
    from apps.core.services.door import Actor
    from apps.core.services.verbs import run_command
    from apps.orgs.models import Customer
    from apps.products.models import Item
    from apps.transactions.models import Order, OrderLine
    customer = Customer.objects.create(company=f'Proof {tag}')
    item = Item.objects.create(name=f'Proof {tag}', ida=f'P-{tag}', quantity={'on_hand': 2, 'on_so': 0, 'allocated': 0})
    order = Order.objects.create(customer_id=customer.pk, security_level=1, status='released', terms='N30')
    line = OrderLine.objects.create(order=order, line_number=1, item={'item_id': item.pk, 'ida': item.ida},
                                    quantity={'active': 5}, price={'unit': 10.0, 'precision': 2})
    admin = Contact.objects.create(email=f'proof-{tag}@example.com', role='admin')
    run_command(Actor(user=admin, kind='user'), 'to_invoice', 'order', order.pk, {})
    line.refresh_from_db(); item.refresh_from_db(); order.refresh_from_db()
    return order, line, item, admin


def _pendings(item):
    from apps.core.models import Pending
    ids = ('item_id', 'batch_id', 'parent_id')       # which record, not what was done
    return [(p.purpose, {k: v for k, v in (p.changes or {}).items() if k not in ids}, p.model_name)
            for p in Pending.objects.filter(model_name='item', record_id=str(item.pk)).order_by('pk')]


def test_order_complete_is_the_same_as_ticking_each_line_by_hand():
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    by_hand, line_a, item_a, admin_a = _part_invoiced_order('a')
    by_command, line_b, item_b, admin_b = _part_invoiced_order('b')
    assert line_a.quantity['remaining'] == line_b.quantity['remaining'] == 3.0
    assert item_a.quantity == item_b.quantity

    # A person ticks the line's complete box (c): one rule, so the same cut (Bill, 2026-11-30).
    quantity = {**line_a.quantity, 'is_complete': True, 'remaining': 0}
    save_record(Actor(user=admin_a, kind='user'), {'lines': [{'id': line_a.pk, '_dirty': True, 'quantity': quantity}]},
                model_key='order', record_id=by_hand.pk, expected_version=by_hand.version)
    by_hand.refresh_from_db()
    save_record(Actor(user=admin_a, kind='user'), {'status': 'complete'}, model_key='order',
                record_id=by_hand.pk, expected_version=by_hand.version)

    client = APIClient()
    client.force_authenticate(user=admin_b)
    assert client.post(f'/wcapi/order/{by_command.pk}/complete/', {'confirm_open_lines': 1}, format='json').status_code == 200

    for o in (by_hand, by_command):
        o.refresh_from_db()
    line_a.refresh_from_db(); line_b.refresh_from_db(); item_a.refresh_from_db(); item_b.refresh_from_db()
    assert by_hand.status == by_command.status == 'complete'
    assert line_a.quantity == line_b.quantity
    assert (line_a.quantity['active'], line_a.quantity['cancel'], line_a.quantity['remaining'], line_a.quantity['staged']) == (2.0, 3.0, 0, 5.0)
    assert _pendings(item_a) == _pendings(item_b) and _pendings(item_a)
    assert item_a.quantity == item_b.quantity


def test_completing_again_changes_nothing(order):
    o, _one, _two, widget = order[:4]
    client = _client()
    _complete(client, o, confirm_open_lines=2)
    widget.refresh_from_db()
    on_so = widget.quantity['on_so']
    again = _complete(client, o)
    assert again.status_code == 200
    widget.refresh_from_db()
    assert widget.quantity['on_so'] == on_so


def test_with_nothing_open_it_completes_at_once():
    from apps.transactions.models import Order
    o = Order.objects.create(security_level=1, status='released')
    assert _complete(_client(), o).status_code == 200
    o.refresh_from_db()
    assert o.status == 'complete'


def test_edit_scope_refuses_before_any_line_is_shown(order):
    from tests.test_order_commands import _grant
    o = order[0]
    _grant('order', 'sales', {'view': ['id', 'status'], 'edit': ['status'], 'scope': {}, 'edit_scope': {'id': -1}})
    response = _complete(_client('sales'), o)
    assert response.status_code == 403 and 'open_lines' not in str(response.content)


def test_manage_passes_the_confirmation_through(order):
    o = order[0]
    client = _client()
    refused = client.post('/wcapi/_manage/', {'action': 'complete_order', 'params': {'order_id': o.pk}}, format='json')
    assert refused.status_code == 409
    done = client.post('/wcapi/_manage/', {'action': 'complete_order',
                                           'params': {'order_id': o.pk, 'confirm_open_lines': 2}}, format='json')
    assert done.status_code == 200, done.content


def test_unticking_complete_puts_the_canceled_quantity_back():
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    order, line, item, admin = _part_invoiced_order('u')
    actor = Actor(user=admin, kind='user')
    save_record(actor, {'lines': [{'id': line.pk, '_dirty': True, 'quantity': {**line.quantity, 'is_complete': True}}]},
                model_key='order', record_id=order.pk, expected_version=order.version)
    line.refresh_from_db(); order.refresh_from_db(); item.refresh_from_db()
    assert (line.quantity['active'], line.quantity['cancel'], line.quantity['remaining']) == (2.0, 3.0, 0)
    assert order.totals['amount'] == 20.0 and item.quantity['on_so'] == 0
    save_record(actor, {'lines': [{'id': line.pk, '_dirty': True, 'quantity': {**line.quantity, 'is_complete': False}}]},
                model_key='order', record_id=order.pk, expected_version=order.version)
    line.refresh_from_db(); order.refresh_from_db(); item.refresh_from_db()
    assert (line.quantity['active'], line.quantity['remaining']) == (5.0, 3.0) and 'cancel' not in line.quantity
    assert order.totals['amount'] == 50.0 and item.quantity['on_so'] == 3


def test_a_work_order_made_from_an_order_names_its_item_and_the_books_agree():
    """Found in the browser, 2026-11-30: the work order line carried no item, so on_wo moved for the
    item while the commitment check expected nothing, and the demo data read out of balance."""
    from apps.products.management.commands.rebuild_commitment_buckets import commitment_gaps
    from apps.transactions.models import WorkOrderLine
    order, line, item, admin = _part_invoiced_order('w')
    OrderLine = type(line)
    OrderLine.objects.filter(pk=line.pk).update(item_fk_id=item.pk)
    client = APIClient()
    client.force_authenticate(user=admin)
    r = client.post('/wcapi/_manage/', {'action': 'spawn_workorder', 'params': {'order_id': order.pk}}, format='json')
    assert r.status_code == 200, r.content
    made = WorkOrderLine.objects.get(metadata__source__order_line_id=line.pk)
    assert made.item.get('item_id') == item.pk
    assert not [g for g in commitment_gaps(item.pk) if g['bucket'] == 'on_wo']


# ── The shipped role data lets the command write what it writes (w10, asked by w11) ───────────
# init-bundle's order edit set `all` had no lines.quantity.cancel, so order~complete on an order
# with open lines answered 403 for every role, admin included. The tests above run on the
# seed's sets, which are built from the schema and had the leaf.

@pytest.mark.parametrize('role', ['admin', 'sales'])
def test_an_admin_and_a_sales_login_complete_an_order_with_open_lines_on_the_shipped_role_data(role, order):
    import json
    from pathlib import Path
    from apps.core.models import Setting
    from apps.core.services import access
    shipped = json.loads((Path(__file__).resolve().parents[1] / 'init-bundle.json').read_text())['settings']
    for key in ('order', 'order_line', 'action'):            # the command also closes the order's backorder action
        config = next(s for s in shipped if s.get('purpose') == 'wc:model' and s.get('parent_model') == key)['config']
        setting = Setting.objects.get(purpose='wc:model', parent_model=key)
        Setting.objects.filter(pk=setting.pk).update(config={**setting.config, 'access': config['access']})
    access.clear_cache()
    o, one, two, _w, _g, backorder, _po = order
    type(one).objects.filter(order=o).update(security_level=1)        # level 0 is seen by an admin alone
    Action.objects.filter(pk=backorder.pk).update(security_level=1)
    try:
        response = _complete(_client(role), o, confirm_open_lines=2)
        assert response.status_code == 200, response.content
        one.refresh_from_db()
        assert (one.quantity['remaining'], one.quantity['cancel'], one.quantity['is_complete']) == (0, 5, True)
    finally:
        access.clear_cache()


@pytest.mark.parametrize('name', ['init-bundle.json', 'settings-bundle.json'])
def test_the_shipped_order_sets_hold_the_cancel_leaf_and_the_migration_adds_it_to_a_stored_one(name):
    import importlib
    import json
    from pathlib import Path
    from django.apps import apps
    from apps.core.models import Setting
    from apps.core.services import access
    shipped = {s['parent_model']: s['config']['access'] for s in
               json.loads((Path(__file__).resolve().parents[1] / name).read_text())['settings']
               if s.get('purpose') == 'wc:model' and s.get('parent_model') in ('order', 'order_line')}
    assert 'lines.quantity.cancel' in shipped['order']['sets']['all']
    assert 'quantity.cancel' in shipped['order_line']['sets']['all']
    assert 'lines.quantity.cancel' not in shipped['order']['sets']['rep_edit']      # a rep is given nothing
    setting = Setting.objects.get(purpose='wc:model', parent_model='order')
    old = {**shipped['order'], 'sets': {k: [leaf for leaf in v if leaf != 'lines.quantity.cancel']
                                        for k, v in shipped['order']['sets'].items()}}
    Setting.objects.filter(pk=setting.pk).update(config={**setting.config, 'access': old})
    importlib.import_module('apps.core.migrations.0110_order_cancel_leaf').forward(apps, None)
    assert Setting.objects.get(pk=setting.pk).config['access'] == shipped['order']
    Setting.objects.filter(pk=setting.pk).update(config=setting.config)
    access.clear_cache()


# ── a rep completes an order of its own (Bill, 2026-12-26, Q705: "yes reps may complete an order entry.
#    Any missing items will have to be cleaned up by staff.") ──────────────────────────────────────────

@pytest.fixture
def reps_order(order):
    """The order as a rep meets it: the shipped role data with lines.quantity.cancel in the set a rep edits an
    order through (all_less_cost_margin; the files and migration core 0110 give it), our own backorder unseen."""
    import json
    from pathlib import Path
    from apps.core.models import Setting
    from apps.core.services import access
    from apps.orgs.models import Customer, Rep
    from apps.transactions.models import Order
    shipped = json.loads((Path(__file__).resolve().parents[1] / 'init-bundle.json').read_text())['settings']
    for key in ('order', 'order_line', 'action'):
        config = next(s for s in shipped if s.get('purpose') == 'wc:model' and s.get('parent_model') == key)['config']
        if key == 'order':
            sets = config['access']['sets']
            sets['all_less_cost_margin'] = sorted({*sets['all_less_cost_margin'], 'lines.quantity.cancel'})
        setting = Setting.objects.get(purpose='wc:model', parent_model=key)
        Setting.objects.filter(pk=setting.pk).update(config={**setting.config, 'access': config['access']})
    access.clear_cache()
    o, one = order[0], order[1]
    mine, theirs = Rep.objects.create(company='Northern Reps'), Rep.objects.create(company='Southern Reps')
    Customer.objects.filter(pk=o.customer_id).update(rep_id=mine.pk, security_level=1)
    Order.objects.filter(pk=o.pk).update(rep_id=mine.pk)
    type(one).objects.filter(order=o).update(security_level=1)
    clients = []
    for rep in (mine, theirs):
        client = APIClient()
        client.force_authenticate(user=Contact.objects.create(email=f'rep-{rep.pk}@example.com', role='rep', rep_id=rep.pk,
                                                              security_level=1))
        clients.append(client)
    yield (*order, *clients)
    access.clear_cache()


def test_a_rep_completes_its_own_order_with_open_lines_after_confirming_them(reps_order):
    o, one, two, widget, _g, backorder, po, rep, _other = reps_order
    asked = _complete(rep, o)
    assert asked.status_code == 409 and asked.json()['error']['code'] == 'open_lines', asked.content
    assert _complete(rep, o, confirm_open_lines=1).json()['error']['code'] == 'count_changed'

    done = _complete(rep, o, confirm_open_lines=2)

    assert done.status_code == 200, done.content
    for row in (o, one, two, backorder, po):
        row.refresh_from_db()
    assert o.status == 'complete'
    assert [(l.quantity['active'], l.quantity['remaining'], l.quantity['cancel']) for l in (one, two)] == [(0, 0, 5), (0, 0, 3)]
    assert backorder.status == 'canceled', 'closed though the rep does not see it'
    assert backorder.comments['process'][-1]['user_id'] == Contact.objects.get(role='rep', rep_id=o.rep_id).pk
    assert po.status == 'released', 'what was made from the lines is for our staff'


def test_a_rep_does_not_complete_another_reps_order(reps_order):
    o, one, *_rest, other = reps_order
    assert _complete(other, o, confirm_open_lines=2).status_code == 404
    o.refresh_from_db(), one.refresh_from_db()
    assert o.status == 'released' and one.quantity.get('cancel') in (None, 0)


@pytest.mark.xfail(strict=False, reason="The bundle files are JPods-init's: lines.quantity.cancel joins order's set "
                   "all_less_cost_margin in both (Q705). Remove this mark with that change.")
@pytest.mark.parametrize('name', ['init-bundle.json', 'settings-bundle.json'])
def test_the_shipped_files_let_a_rep_complete_an_order_with_open_lines(name):
    import json
    from pathlib import Path
    rows = json.loads((Path(__file__).resolve().parents[1] / name).read_text())['settings']
    acc = next(s for s in rows if s.get('purpose') == 'wc:model' and s.get('parent_model') == 'order')['config']['access']
    assert acc['roles']['rep']['edit'] == ['@all_less_cost_margin']
    assert 'lines.quantity.cancel' in acc['sets']['all_less_cost_margin']
