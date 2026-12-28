"""Corrections through a count workorder — plan §16b/§16c (Bill, 2026-09-24/26).

"Adjustments only happen in a workorder." A count line carries what was counted; the line sets
its own book (staged) when first saved; its Pending is the variance, and a re-count posts only
the difference. An adjust line carries a change and its reason (comments.process). Found stock
lands in a layer of the line's own at the line's cost; missing stock comes off the layers. The
line never changes on_hand itself — its Pending's applier does — and once it has moved stock it
is the record: it cannot be deleted.
~/Allie/readmes/assessments/2026-09-24-one-route-per-verb.md §16b, §16c
"""
import pytest

from tests.test_stock_layers_follow_sales import _balanced, _issued, _on_hand, _stocked

pytestmark = pytest.mark.django_db


def _count_wo(**header):
    from apps.transactions.models import WorkOrder
    return WorkOrder.objects.create(kind='count', **header)


def _count(wo, item, counted, *, line_type='count', staged=None, cost=4.0, reason='', physical=None):
    from apps.transactions.models import WorkOrderLine
    quantity = {'active': counted}
    if staged is not None:
        quantity['staged'] = staged
    extra = {'physical': physical} if physical else {}
    comments = {'process': [{'user': 'Tester', 'mgs': reason}]} if reason else {}
    return WorkOrderLine.objects.create(
        workorder=wo, line_type=line_type, item={'item_id': item.pk, 'id_num': item.pk, 'description': item.name},
        quantity=quantity, cost={'unit': cost}, comments=comments, **extra)


def _recount(line, counted):
    line.refresh_from_db()
    line.quantity = {**line.quantity, 'active': counted}
    line.save()


def _events(line):
    line.refresh_from_db()
    return [e for e in line.events if isinstance(e, dict)]


def test_a_count_takes_its_own_book_and_posts_the_variance():
    item, _ = _stocked()                                   # 15 on hand
    line = _count(_count_wo(), item, 12, staged=99)        # the editor's staged is ignored
    line.refresh_from_db()
    assert line.quantity['staged'] == 15
    assert _on_hand(item) == 12
    assert _issued(item) == [3, 0, 0]                      # missing stock, consumed FIFO
    [event] = _events(line)
    assert (event['kind'], event['book'], event['counted'], event['variance']) == ('count', 15, 12, -3)
    assert event['moved_during_count'] is False
    assert line.quantity['remaining'] == 0
    assert _balanced(item)


def test_a_recount_posts_only_the_difference():
    item, _ = _stocked()
    line = _count(_count_wo(), item, 12)
    _recount(line, 14)                                     # 2 of the missing found after all
    assert _on_hand(item) == 14
    assert _issued(item) == [1, 0, 0]
    assert len(_events(line)) == 2
    assert _balanced(item)


def test_found_stock_lands_in_a_layer_of_its_own_at_the_line_cost():
    from apps.products.models.inventory_layer import InventoryLayer
    item, _ = _stocked()
    line = _count(_count_wo(), item, 18, cost=4.0)
    assert _on_hand(item) == 18
    line.refresh_from_db()
    layer = InventoryLayer.objects.get(pk=line.inventory_layer_id)
    assert float(layer.quantity['received']) == 3 and float(layer.cost['landed']) == 4.0
    _recount(line, 16)                                     # less found: its own layer comes down
    layer.refresh_from_db()
    # A layer's received is fixed (Bill, 2026-09-28): what comes down is issued from it.
    assert float(layer.quantity['received']) == 3 and float(layer.remaining_qty()) == 1
    assert _on_hand(item) == 16
    assert _balanced(item)


def test_a_count_matching_the_book_still_records_that_it_happened():
    item, _ = _stocked()
    line = _count(_count_wo(), item, 15)
    [event] = _events(line)
    assert event['variance'] == 0 and event['qty'] == 0
    assert _on_hand(item) == 15


def test_an_adjust_line_needs_its_reason():
    from apps.core.services.door import Refused
    item, _ = _stocked()
    wo = _count_wo()
    with pytest.raises(Refused) as refused:
        _count(wo, item, -2, line_type='adjust')
    assert refused.value.code == 'reason_required'
    line = _count(wo, item, -2, line_type='adjust', reason='dropped two')
    assert _on_hand(item) == 13
    [event] = _events(line)
    assert event['reason'] == 'dropped two'


def test_a_counted_line_cannot_be_deleted():
    from apps.core.services.door import Refused
    item, _ = _stocked()
    line = _count(_count_wo(), item, 12)
    with pytest.raises(Refused) as refused:
        line.delete()
    assert refused.value.code == 'count_recorded'


def test_the_book_never_moves_after_the_count():
    from apps.core.services.door import Refused
    item, _ = _stocked()
    line = _count(_count_wo(), item, 12)
    line.refresh_from_db()
    line.quantity = {**line.quantity, 'staged': 20}
    with pytest.raises(Refused) as refused:
        line.save()
    assert refused.value.code == 'count_book_fixed'


def test_a_count_naming_a_layer_takes_missing_stock_from_it():
    from apps.products.models.inventory_layer import InventoryLayer
    item, warehouse = _stocked()
    newest = InventoryLayer.objects.filter(item_id=item.pk).order_by('-id').first()
    _count(_count_wo(), item, 13, physical={'layer_id': newest.pk})
    assert _issued(item) == [0, 0, 2]
    assert _balanced(item)


def test_a_count_workorder_takes_only_count_and_adjust_lines_of_tracked_items():
    from apps.core.services.door import Refused
    from apps.products.models import Item
    item, _ = _stocked()
    wo = _count_wo()
    with pytest.raises(Refused) as refused:
        _count(wo, item, 3, line_type='product')
    assert refused.value.code == 'count_line_type'
    labor = Item.objects.create(name='Labor', flags={'not_tracked': True})
    with pytest.raises(Refused) as refused:
        _count(wo, labor, 3)
    assert refused.value.code == 'item_not_tracked'


def test_a_correction_saved_through_the_door_needs_the_person_responsible():
    from apps.core.services.door import Refused
    from apps.core.services.save_line_processing import process_lines
    item, _ = _stocked()
    wo = _count_wo()
    with pytest.raises(Refused) as refused:
        process_lines(wo, {'lines': [{'id': -1, 'line_type': 'count', 'quantity': {'active': 12},
                                      'item': {'item_id': item.pk}}]}, 'workorder', actor=None)
    assert refused.value.code == 'counter_required'


# ── found stock and no cost (Q560) ───────────────────────────────────────────────────────────

def _saved_through_the_door(item, line_type, quantity, cost=None, line=None):
    """A count workorder's line as a screen saves it: (the line, the messages the person is shown)."""
    from apps.core.models import Contact
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    from apps.transactions.models import WorkOrderLine
    counter = Contact.objects.filter(email='counter@example.com').first() or \
        Contact.objects.create(email='counter@example.com', is_superuser=True)
    sent = {'_dirty': True, 'quantity': {'active': quantity}}
    if line is None:
        sent.update(line_type=line_type, item={'item_id': item.pk}, comments={'process': [{'mgs': 'found'}]})
    else:
        sent['id'] = line.pk
    if cost is not None:
        sent['cost'] = {'unit': cost}
    wo = line.workorder if line is not None else _count_wo()
    done = save_record(Actor(user=counter), {'lines': [sent]}, model_key='workorder', record_id=wo.pk)
    return WorkOrderLine.objects.filter(workorder=wo).latest('pk'), [m for m in done.messages if 'cost' in m]


def _layer_unit(line):
    from apps.products.models.inventory_layer import InventoryLayer
    return float(InventoryLayer.objects.get(parent_model='workorderline', parent_id=line.pk).cost['landed'])


@pytest.mark.parametrize('line_type, quantity', [('count', 18), ('adjust', 3)])
@pytest.mark.parametrize('cost', [None, 0])
def test_found_stock_with_no_cost_or_a_zero_takes_the_average_and_the_person_is_told(line_type, quantity, cost):
    item, _ = _stocked()
    item.refresh_from_db()
    average = item.cost['avg']
    type(item).objects.filter(pk=item.pk).update(cost={**item.cost, 'standard': average + 9, 'last': average + 5})
    line, said = _saved_through_the_door(item, line_type, quantity, cost)
    assert _on_hand(item) == 18
    assert _layer_unit(line) == line.cost['unit'] == pytest.approx(average)
    item.refresh_from_db()
    assert item.cost['avg'] == pytest.approx(average), 'the average did not move'
    assert len(said) == 1 and 'zero or not given for the 3 found' in said[0] and 'average cost' in said[0], said
    assert str(average) not in said[0], 'a counter may not be shown cost'


def test_a_cost_given_for_found_stock_stands_and_nothing_is_said():
    item, _ = _stocked()
    line, said = _saved_through_the_door(item, 'count', 18, 7.5)
    assert _layer_unit(line) == 7.5 and said == []


def test_missing_stock_says_nothing_of_cost():
    item, _ = _stocked()
    _line, said = _saved_through_the_door(item, 'count', 12, 0)
    assert _on_hand(item) == 12 and said == []


def test_a_small_average_is_not_rounded_to_zero():
    from decimal import Decimal
    from tests.test_workorder_build import _item
    item = _item('Washer', stock='100', cost='0.004')
    line, _said = _saved_through_the_door(item, 'adjust', 10)
    assert Decimal(str(_layer_unit(line))) == Decimal('0.004')


@pytest.mark.parametrize('standard, unit, words', [(6, 6.0, 'its standard cost'), (0, 0.0, 'no cost to use')])
def test_on_demo_data_found_stock_with_no_average_says_what_was_used(demo_data, standard, unit, words):
    from tests.test_workorder_build import _item
    _item('Other', stock='1', cost='1')                         # a warehouse to land in
    item = _item('Never bought', cost=str(standard))
    line, said = _saved_through_the_door(item, 'adjust', 2)
    assert _layer_unit(line) == unit and words in said[0], said
    assert not _told(item)


def _told(item):
    from apps.core.services.verbs import open_admin_actions
    return list(open_admin_actions(refs__found_without_cost__item_id=item.pk))


def test_on_live_data_found_stock_with_no_average_comes_in_at_0_and_is_reported_once():
    """Q797: "In real data, we should report these to users to clean up." """
    from apps.core.models import Action
    from tests.test_workorder_build import _item
    _item('Other', stock='1', cost='1')                         # a warehouse to land in
    item = _item('Never bought', cost='6')
    first, said = _saved_through_the_door(item, 'adjust', 2)
    assert _on_hand(item) == 2 and first.cost['unit'] == _layer_unit(first) == 0
    assert 'in stock at 0' in said[0] and 'the admins are told' in said[0], said
    [action] = _told(item)
    second, _said = _saved_through_the_door(item, 'adjust', 3)
    [action] = _told(item)
    assert action.refs['found_without_cost']['lines'] == [first.pk, second.pk]
    assert second.workorder.ida in action.description['en']
    Action.objects.filter(pk=action.pk).update(status='complete', kanban_column='Complete')
    _saved_through_the_door(item, 'adjust', 1)
    [again] = _told(item)
    assert again.pk != action.pk


@pytest.mark.parametrize('first, cost', [(None, 5.0), (2.0, 5.0), (2.0, 0)])
def test_a_new_cost_does_not_ride_in_with_more_found(first, cost):
    """Review of fix/rulings2, R2: 3 found, then 4 at another cost in one save. The line said 5 and its
    first layer the old cost."""
    from apps.core.services.door import Refused
    item = _never_bought()
    line, _said = _saved_through_the_door(item, 'adjust', 3, first)
    with pytest.raises(Refused) as refused:
        _saved_through_the_door(item, 'adjust', 4, cost, line=line)
    assert refused.value.code == 'found_cost_fixed' and 'Value Found Stock' in refused.value.message
    line.refresh_from_db()
    assert (line.quantity['active'], line.cost['unit'], _layer_unit(line)) == (3, first or 0, first or 0)


@pytest.mark.parametrize('first', [None, 2.0])
def test_more_found_comes_in_at_the_cost_the_line_has(first):
    """The average has moved since: more found on a line whose stock is in at 0 stays at 0 with it."""
    from apps.products.models.inventory_layer import InventoryLayer
    item = _never_bought()
    line, _said = _saved_through_the_door(item, 'adjust', 3, first)
    _saved_through_the_door(item, 'adjust', 5, 10.0)
    line, said = _saved_through_the_door(item, 'adjust', 4, line=line)
    units = {layer.cost['landed'] for layer in InventoryLayer.objects.filter(parent_model='workorderline', parent_id=line.pk)}
    line.refresh_from_db()
    assert units == {line.cost['unit']} == {first or 0}
    assert bool(said) == (first is None)


def _never_bought():
    from tests.test_workorder_build import _item
    _item('Other', stock='1', cost='1')                         # a warehouse to land in
    return _item('Never bought', cost='6')


@pytest.mark.parametrize('cost', [0, 5.0])
def test_the_cost_of_found_stock_already_in_does_not_change_on_the_line(cost):
    """Review of fix/s1-stock, A4: the line read 0 while its layer held 2.00."""
    from apps.core.services.door import Refused
    item, _ = _stocked()
    line, _said = _saved_through_the_door(item, 'adjust', 3, 2.0)
    with pytest.raises(Refused) as refused:
        _saved_through_the_door(item, 'adjust', 3, cost, line=line)
    assert refused.value.code == 'found_cost_fixed' and 'adjust the stock out' in refused.value.message
    line.refresh_from_db()
    assert line.cost['unit'] == _layer_unit(line) == 2.0
    _saved_through_the_door(item, 'adjust', 0, line=line)       # out, then in again at the right cost
    line, _said = _saved_through_the_door(item, 'adjust', 3, 5.0, line=line)
    line.inventory_layer.refresh_from_db()
    assert line.cost['unit'] == line.inventory_layer.cost['landed'] == 5.0


def test_a_recount_that_finds_stock_later_is_costed_too():
    item, _ = _stocked()
    line, _said = _saved_through_the_door(item, 'count', 12)
    line, said = _saved_through_the_door(item, 'count', 17, line=line)
    item.refresh_from_db()
    assert _on_hand(item) == 17 and 'for the 2 found' in said[0]
    assert _layer_unit(line) > 0
