"""A cost an agent's act sets on stock is logged, whichever record the agent saved (final review 3).

The ruling (Q656, Q664, Q666): Alice may set costs, the users are alerted, a running log the users
clear. The log was written only when the agent saved a record that holds one. Two roads passed
it by: a receipt line (the Pending applier writes the layer and moves the item's average), and an
order line's cost copied into a work order by spawn_workorder. Now every item, layer, work order,
BOM and serial written during an agent's act is read as stored before and compared after.
"""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Action, Contact
from apps.core.services import cost_log
from apps.core.services.door import Actor
from apps.core.services.new import new_record
from apps.core.services.save import save_record
from apps.products.models.inventory_layer import InventoryLayer

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('model_defaults')]


@pytest.fixture
def people():
    made = {role: Contact.objects.create(email=f'{role}@act.fake', role=role, is_staff=True)
            for role in ('admin', 'agent')}
    made['agent'].name_first, made['agent'].name_last = 'Alice', 'Agent'
    made['agent'].save()
    return made


@pytest.fixture
def item():
    from tests.conftest import ItemFactory
    it = ItemFactory()
    it.cost = {'standard': 40, 'last': 45}
    it.price = {'base': 100, 'retail': 100}
    it.security_level = 1
    it.quantity = {'on_hand': 0, 'on_po': 0, 'on_rc': 0, 'allocated': 0, 'available': 0}
    it.save()
    it.refresh_from_db()
    return it


@pytest.fixture
def warehouse():
    from apps.products.models import Warehouse
    return Warehouse.objects.create(name='Act WH', code='ACTWH')


def _as(user):
    return Actor(user=user, kind='user', source='wcapi')


def _saved_line(user, model_key, sent, item, **header):
    """A new document of theirs with one line of 2, saved through the door: (document, line, result)."""
    doc = new_record(_as(user), model_key, {}).obj
    result = save_record(_as(user), {'id': doc.pk, 'version': doc.version, **header, 'lines': [
        {'id': -1, '_dirty': True, 'item': {'item_id': item.pk}, 'quantity': {'active': 2}, **sent}]},
        model_key=model_key)
    doc.refresh_from_db()
    return doc, doc.lines.get(), result


def _log(record, key):
    record.refresh_from_db()
    return [(e['path'], e['old'], e['new'], e['by_name'], e['why'])
            for e in cost_log.log_of(key, {f.name: getattr(record, f.attname) for f in record._meta.concrete_fields})]


def _standing():
    return Action.objects.filter(refs__has_key='cost_log')


def test_an_agents_receipt_line_cost_is_logged_on_the_layer_and_the_item_it_stocks(people, item, warehouse):
    """Seen in the review: a receipt line at 0.01 for an item costing 45. The layer landed at 0.01
    and item.cost.avg became 0.01, with no entry anywhere and no Action."""
    _doc, _line, result = _saved_line(people['agent'], 'receipt', {'warehouse_id': warehouse.pk, 'cost': {'unit': 0.01}}, item)
    layer = InventoryLayer.objects.get(item_id=item.pk)
    assert layer.cost['landed'] == 0.01
    assert _log(layer, 'inventory_layer') == [('cost.unit_po', None, 0.01, 'Alice Agent', 'set by an agent')]
    assert ('cost.avg', None, 0.01, 'Alice Agent', 'set by an agent') in _log(item, 'item')
    action = _standing().get()                                                  # and the admins are told
    assert [p['id'] for p in action.assigned_to] == [people['admin'].pk]
    assert any('cost log' in str(m) for m in result.messages)                   # and so is the agent


@pytest.mark.parametrize('sent', [{}, {'cost': {'unit': 45}}], ids=['no cost', 'typed the item\'s cost'])
def test_an_agents_receipt_at_the_items_own_cost_is_no_anomaly(sent, people, item, warehouse):
    _saved_line(people['agent'], 'receipt', {'warehouse_id': warehouse.pk, **sent}, item)
    layer = InventoryLayer.objects.get(item_id=item.pk)
    assert layer.cost['landed'] == 45.0
    assert _log(layer, 'inventory_layer') == [] and _log(item, 'item') == [] and not _standing().exists()


@pytest.mark.parametrize('typed_by', ['admin', 'agent'])
def test_an_agents_receipt_at_a_purchase_lines_price_that_is_not_the_items_cost_is_logged(typed_by, people, item, warehouse):
    """The receipt line is filled at the purchase line's price (final review 6), and the layer is
    still measured against the item's cost: who typed the purchase's price is not known (a
    purchase holds no log), so an agent's own 0.01 on a purchase would otherwise reach stock
    unseen by receiving it."""
    from apps.orgs.models import Vendor
    _purchase, bought, _ = _saved_line(people[typed_by], 'purchase', {'cost': {'unit': 30}}, item,
                                       vendor_id=Vendor.objects.create(company='Act Vendor').pk)
    assert not _standing().exists()                                             # a purchase values no stock
    _saved_line(people['agent'], 'receipt', {
        'warehouse_id': warehouse.pk, 'refs': {'source': {'purchase_line_id': bought.pk}}}, item)
    layer = InventoryLayer.objects.get(item_id=item.pk)
    assert layer.cost['landed'] == 30.0
    assert [(path, old, new) for path, old, new, _by, _why in _log(layer, 'inventory_layer')] == [('cost.unit_po', None, 30.0)]
    assert ('cost.avg', None, 30.0, 'Alice Agent', 'set by an agent') in _log(item, 'item')
    assert _standing().count() == 1


def test_a_persons_receipt_at_any_cost_is_not_logged(people, item, warehouse):
    _saved_line(people['admin'], 'receipt', {'warehouse_id': warehouse.pk, 'cost': {'unit': 0.01}}, item)
    layer = InventoryLayer.objects.get(item_id=item.pk)
    assert _log(layer, 'inventory_layer') == [] and _log(item, 'item') == [] and not _standing().exists()


def _spawn(user, order):
    client = APIClient()
    client.force_authenticate(user=user)
    return client.post('/wcapi/_manage/', {'action': 'spawn_workorder', 'params': {'order_id': order.pk}}, format='json')


@pytest.mark.parametrize('role, logged', [('agent', True), ('admin', False)])
def test_an_order_line_cost_an_agent_spawns_into_a_work_order_is_logged_on_the_work_order(role, logged, people, item):
    """The second road: an agent's order line at 0.01 (a sell document holds no log, Q670), then
    spawn_workorder copies the cost to the build line, which becomes the layer when it is built."""
    from apps.orgs.models import Customer
    from apps.transactions.models import WorkOrder
    buyer = Customer.objects.create(company='Act Buyer', security_level=1)
    order, _line, _ = _saved_line(people['agent'], 'order', {'cost': {'unit': 0.01}, 'price': {'unit': 100}}, item,
                                  customer_id=buyer.pk)
    assert not _standing().exists()

    response = _spawn(people[role], order)

    assert response.status_code == 200, response.content
    made = WorkOrder.objects.get(parent_model='order', parent_id=order.pk)
    assert made.lines.get().cost['unit'] == 0.01
    entries = [(path, old, new) for path, old, new, _by, _why in _log(made, 'workorder')]
    assert entries == ([(f'line {made.lines.get().line_number} cost.unit', None, 0.01)] if logged else [])
    assert _standing().exists() == logged


def test_an_agents_act_that_only_uses_stock_up_logs_nothing(people, item, warehouse):
    """Two layers at different costs: using one up moves the item's average. Nobody set a cost."""
    from decimal import Decimal
    from apps.products.services.inventory.inventory_layers import consume_fifo, create_layer
    create_layer(item.pk, warehouse.pk, Decimal('2'), Decimal('40'))
    create_layer(item.pk, warehouse.pk, Decimal('2'), Decimal('50'))
    item.refresh_from_db()
    before = item.cost['avg']
    with cost_log.act(_as(people['agent'])):
        consume_fifo(item.pk, Decimal('2'), warehouse_id=warehouse.pk)
        assert cost_log.settle() == []
    item.refresh_from_db()
    assert item.cost['avg'] != before and _log(item, 'item') == [] and not _standing().exists()


def test_the_act_is_closed_when_the_verb_is_refused(people, item):
    from apps.core.services.door import Refused
    with pytest.raises(Refused):
        save_record(_as(people['agent']), {'id': item.pk, 'version': item.version + 7, 'name': 'Stale'}, model_key='item')
    assert cost_log._ACT.get() is None
