"""The inventory adjustment walked whole through /wcapi/, as the screen does it and as each role that may (Q847).

The browser pass of 2026-12-30 (defect 1) could not save a line: the form marks a line it added with ``_new`` and
the save answered 403 "Not permitted to write on workorder: lines._new". Every earlier test of the adjustment saved
with ``save_record`` as the system and went through the door only for Preview and Complete, so the door's own check
of what a role may write on a line was never asked about a line the screen had made.

The requests are the screen's: ``POST /wcapi/workorder/`` (new), ``PUT`` kind and config.adjustment
(api/workorderApi.startAdjustment), ``PUT`` the header's reason with the lines AdjustmentPanel.add builds and
useRecordForm.saveBody sends, then ``adjustment_preview`` and ``complete``.
"""
import pytest

from tests.command_roles import login, result, run, shipped_access  # noqa: F401
from tests.test_inventory_adjustment import INVENTORY, SHRINK, VARIANCE, _posted_stock, clean, dollars, in_gl
from tests.test_stock_layers_follow_sales import _on_hand

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]


def _ok(response):
    assert response.status_code in (200, 201), response.content
    return response.json()['data']


def start(client):
    """The side menu's Inventory Adjustment, and New workorder's button: a new workorder made a count that is one."""
    made = _ok(client.post('/wcapi/workorder/', {}, format='json'))
    _ok(client.put(f"/wcapi/workorder/{made['id']}/", {'kind': 'count', 'config': {'adjustment': {}}}, format='json'))
    return made['id']


def screen_line(number, item, **says):
    """A line as AdjustmentPanel adds it: a negative id of the screen's own, ``_new`` and ``_dirty``."""
    return {'id': -number, '_new': True, '_dirty': True, 'line_type': 'restate',
            'item': {'item_id': item.pk, 'ida_item': item.ida, 'description': item.name}, 'adjustment': says}


def read(client, pk):
    return _ok(client.get(f'/wcapi/workorder/{pk}/'))


@pytest.mark.parametrize('role, posts', [('warehouse', False), ('production', False), ('accounting', True), ('admin', True)])
def test_a_role_that_may_adjust_walks_it_from_the_menu_to_complete(shipped_access, role, posts):  # noqa: F811
    item, other = _posted_stock((10, 4.0)), _posted_stock((6, 2.0))
    client = login(role)[1]
    pk = start(client)

    saved = client.put(f'/wcapi/workorder/{pk}/', {
        'config': {'adjustment': {'reason': 'Shelf count 30 December'}},
        'lines': [screen_line(1, item, new_quantity='7'),      # a number input hands the screen its text
                  screen_line(2, other, change='2', reason='Found in the back')],
    }, format='json')
    assert saved.status_code == 200, saved.content
    record = read(client, pk)
    record = record.get('record', record)
    lines = {line['item']['item_id']: line for line in record['lines']}
    assert set(lines) == {item.pk, other.pk} and all(line['id'] > 0 for line in lines.values())
    assert lines[item.pk]['adjustment']['new_quantity'] == 7 and lines[item.pk]['adjustment']['on_hand'] == 10
    assert '_new' not in lines[item.pk]                                    # a signal, never a field of the line

    shown = result(run(client, 'workorder', pk, 'adjustment_preview'))
    assert shown['missing'] == [] and shown['may_post'] is posts
    assert dollars(shown) == {INVENTORY: -8.0, SHRINK: 8.0}                # 3 out at 4.00, 2 in at 2.00
    done = result(run(client, 'workorder', pk, 'complete', {'stamp': shown['stamp']}))
    assert done['adjustment']['posted'] is posts
    assert (_on_hand(item), _on_hand(other)) == (7, 8)
    from apps.transactions.models import WorkOrder
    wo = WorkOrder.objects.get(pk=pk)
    if not posts:
        assert in_gl(wo) == {}
        result(run(login('accounting')[1], 'workorder', pk, 'journalize'))
    assert in_gl(wo) == dollars(shown)
    clean(item, other)


@pytest.mark.parametrize('role', ['accounting', 'admin'])
def test_a_new_cost_and_its_account_go_in_on_a_line_the_screen_added(shipped_access, role):  # noqa: F811
    item = _posted_stock((10, 4.0))
    client = login(role)[1]
    pk = start(client)
    saved = client.put(f'/wcapi/workorder/{pk}/', {'lines': [
        screen_line(1, item, new_cost=5, reason='New price from the vendor', account=VARIANCE)]}, format='json')
    assert saved.status_code == 200, saved.content
    shown = result(run(client, 'workorder', pk, 'adjustment_preview'))
    assert shown['missing'] == [] and dollars(shown) == {INVENTORY: 10.0, VARIANCE: -10.0}
    assert result(run(client, 'workorder', pk, 'complete', {'stamp': shown['stamp']}))['adjustment']['posted'] is True
    item.refresh_from_db()
    assert item.cost['avg'] == 5


def test_a_saved_line_is_changed_and_another_added_in_one_save(shipped_access):  # noqa: F811
    """The second save of the form: the saved line goes with its id and ``_dirty``, the added one with ``_new``."""
    item, other = _posted_stock((10, 4.0)), _posted_stock((6, 2.0))
    client = login('warehouse')[1]
    pk = start(client)
    _ok(client.put(f'/wcapi/workorder/{pk}/', {'lines': [screen_line(1, item, new_quantity=7)]}, format='json'))
    record = read(client, pk)
    [line] = record.get('record', record)['lines']
    again = client.put(f'/wcapi/workorder/{pk}/', {'lines': [
        {'id': line['id'], '_dirty': True, 'adjustment': {**line['adjustment'], 'new_quantity': 8}},
        screen_line(1, other, change=-1)]}, format='json')
    assert again.status_code == 200, again.content
    shown = result(run(client, 'workorder', pk, 'adjustment_preview'))
    assert dollars(shown) == {INVENTORY: -10.0, SHRINK: 10.0}              # 2 out at 4.00 and 1 out at 2.00


@pytest.mark.parametrize('signal', ['_new', '_dirty', '_index'])
def test_a_signal_on_a_line_is_not_a_field_the_role_must_be_given(shipped_access, signal):  # noqa: F811
    """The door's own check, by itself: no role's list names an underscore signal, and none has to."""
    from apps.core.services.door import Actor
    from apps.transactions.views.wcapi import _not_enumerated
    actor = Actor(kind='user', source='wcapi', user=login('warehouse')[0])
    payload = {'lines': [{'id': -1, signal: 1 if signal == '_index' else True, 'line_type': 'restate'}]}
    assert _not_enumerated(actor, 'workorder', payload) == []
    assert _not_enumerated(actor, 'workorder', {'lines': [{'id': -1, '_nwe': True}]}) == ['lines._nwe']


def test_a_field_no_role_was_given_is_still_refused_on_a_line(shipped_access):  # noqa: F811
    item = _posted_stock((10, 4.0))
    client = login('warehouse')[1]
    pk = start(client)
    refused = client.put(f'/wcapi/workorder/{pk}/', {'lines': [
        {**screen_line(1, item, new_quantity=7), 'not_a_field': 1}]}, format='json')
    assert refused.status_code == 403 and 'lines.not_a_field' in refused.json()['message']
    assert '_new' not in refused.json()['message']
