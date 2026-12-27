"""Removing a dataset takes the rows its bundle loaded and no others (review of the packer, 3).

A copy of a sample record is the person's own, so the bundle's tag does not travel with it; and a
serial unit or stock layer a person made on a sample item stops the removal, by name."""
import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.core.models import Action
from apps.core.services.door import Actor
from apps.core.services.record_clone import clone
from apps.products.models import InventoryLayer, Item, Serial, Warehouse
from apps.transactions.models import WorkOrder, WorkOrderLine

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('demo_data')]
TAG = {'demo_source': 'demo-baseline'}


def _tag(record):
    type(record).objects.filter(pk=record.pk).update(refs={**(record.refs or {}), **TAG})
    record.refresh_from_db()
    return record


def test_a_clone_of_a_sample_work_order_and_action_is_the_persons_own():
    item = Item.objects.create(name='Span', ida='SPAN-1')
    order = WorkOrder.objects.create(security_level=1)
    line = WorkOrderLine.objects.create(workorder=order, line_number=10, item={'item_id': item.pk, 'ida': 'SPAN-1'},
                                        item_fk=item, quantity={'active': 1})
    action = Action.objects.create(ida='act-sample', security_level=1)
    for record in (order, line, action):
        _tag(record)
    made_order = WorkOrder.objects.get(pk=clone(Actor.system(), 'workorder', order)['clone_id'])
    made_action = Action.objects.get(pk=clone(Actor.system(), 'action', action)['clone_id'])
    [made_line] = list(made_order.lines.all())
    for made in (made_order, made_line, made_action):
        assert not made.refs.get('demo_source'), type(made).__name__
    call_command('remove_demo_data')
    assert not WorkOrder.objects.filter(pk=order.pk).exists() and not Action.objects.filter(pk=action.pk).exists()
    assert WorkOrder.objects.filter(pk=made_order.pk).exists() and Action.objects.filter(pk=made_action.pk).exists()


def test_a_copy_made_by_the_admin_tool_is_the_persons_own():
    from apps.core.admin_functions.record_functions import _copy_records
    action = _tag(Action.objects.create(ida='act-sample'))
    [copy_id] = _copy_records({'model': 'action', 'ids': [action.pk]})['data']['created_ids']
    assert not Action.objects.get(pk=copy_id).refs.get('demo_source')
    action.refresh_from_db()
    assert action.refs['demo_source'] == 'demo-baseline'


@pytest.mark.parametrize('kind', ['serial', 'layer'])
def test_a_persons_unit_or_stock_on_a_sample_item_stops_the_removal_by_name(kind):
    item = _tag(Item.objects.create(name='Pod', ida='POD-1'))
    if kind == 'serial':
        mine = Serial.objects.create(item_id=item.pk, item_ida='POD-1', serial_ida='MINE-1')
    else:
        shelf = Warehouse.objects.create(name='Shelf', code='SH1')
        mine = InventoryLayer.objects.create(item=item, warehouse=shelf, quantity={'received': 1, 'remaining': 1})
    with pytest.raises(CommandError, match=rf'{kind}.*\b{mine.pk}\b'):
        call_command('remove_demo_data')
    assert Item.objects.filter(pk=item.pk).exists() and type(mine).objects.filter(pk=mine.pk).exists()


def test_a_tagged_unit_goes_with_its_item():
    item = _tag(Item.objects.create(name='Pod', ida='POD-1'))
    unit = _tag(Serial.objects.create(item_id=item.pk, item_ida='POD-1', serial_ida='P-1'))
    call_command('remove_demo_data')
    assert not Item.objects.filter(pk=item.pk).exists() and not Serial.objects.filter(pk=unit.pk).exists()
