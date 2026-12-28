"""A work order made from an order builds what each order line has left (quantity.remaining), the same as
an invoice made from it (Bill, 2026-12-07: "Let's standardize of .remaining in our line base"), and only
items that are made: they have a bill of materials or are tracked (Bill, 2026-12-24, Q568). It built every
line's whole quantity, invoiced or not, charges included (L4a-002)."""
import pytest

from apps.core.services.door import Refused
from apps.transactions.models.base_line_model import left_to_convert
from tests.test_workorder_build import _bom, _item, _q

pytestmark = pytest.mark.django_db


def _spawn(order):
    from apps.transactions.models import WorkOrderLine
    from apps.transactions.services.production_fulfill import spawn_workorder
    from apps.core.services.door import Actor
    made = spawn_workorder(Actor.system(source='test'), order.pk)
    lines = WorkOrderLine.objects.filter(workorder_id=made['workorder_id'])
    return made, {line.refs['source']['order_line_id']: line for line in lines}


def _add(order, number, item, qty):
    from apps.transactions.models import OrderLine
    return OrderLine.objects.create(
        order=order, line_number=number, price={'unit': 10.0, 'precision': 2}, quantity={'active': qty},
        item={'item_id': item.pk, 'ida_item': item.ida} if item else {'description': 'Rush charge'})


@pytest.fixture
def order():
    from apps.orgs.models import Customer
    from apps.transactions.models import Order
    return Order.objects.create(customer_id=Customer.objects.create(company='Work Order Co').pk,
                                security_level=1, status='released')


def _invoice(order, line, qty):
    from apps.transactions.models import Invoice, InvoiceLine
    invoice = Invoice.objects.create(customer_id=order.customer_id, security_level=1, status='released',
                                     parent_model='order', parent_id=order.pk)
    InvoiceLine.objects.create(invoice=invoice, line_number=1, item=line.item, quantity={'active': qty},
                               price={'unit': 10.0, 'precision': 2}, refs={'source': {'order_line_id': line.pk}})
    line.refresh_from_db()


def test_a_work_order_builds_what_the_order_has_left(order):
    from apps.products.management.commands.rebuild_commitment_buckets import commitment_gaps
    widget = _item('Widget', stock='100', cost='2')
    part, whole, done = _add(order, 1, widget, 5), _add(order, 2, widget, 3), _add(order, 3, widget, 2)
    _invoice(order, part, 2)
    _invoice(order, done, 2)
    assert (part.quantity['remaining'], done.quantity['remaining']) == (3, 0)

    made, lines = _spawn(order)

    assert set(lines) == {part.pk, whole.pk} and made['line_count'] == 2
    for source in (part, whole):
        quantity = lines[source.pk].quantity
        assert (quantity['active'], quantity['staged'], quantity['remaining']) == (3, 3, 3), quantity
    assert _q(widget, 'on_wo') == 6 and commitment_gaps(widget.pk) == []
    assert 'WIDGET (nothing left on the order)' in made['messages'][0]


def test_only_made_items_go_on_the_work_order_and_the_others_are_named(order):
    stocked, kit, labor = _item('Stocked'), _item('Kit', not_tracked=True), _item('Labor', not_tracked=True)
    _bom(kit, stocked, '2')                                     # not tracked, but it has a bill of materials
    kept = [_add(order, 1, stocked, 1), _add(order, 2, kit, 1)]
    _add(order, 3, labor, 4)
    _add(order, 4, None, 1)
    _add(order, 5, stocked, -2)                                 # a return: it was built as 2
    made, lines = _spawn(order)
    assert set(lines) == {line.pk for line in kept}
    [said] = made['messages']
    assert 'LABOR (not a made' in said and 'Rush charge (not a made' in said and 'STOCKED (a return)' in said


def test_an_order_with_nothing_to_make_is_refused_and_makes_no_work_order(order):
    from apps.transactions.models import WorkOrder
    _add(order, 1, _item('Labor', not_tracked=True), 4)
    with pytest.raises(Refused) as refused:
        _spawn(order)
    assert refused.value.code == 'nothing_to_make' and 'LABOR' in refused.value.message
    assert not WorkOrder.objects.exists()


def test_a_work_order_line_carries_no_document_status(order):
    _add(order, 1, _item('Widget'), 1)
    _made, lines = _spawn(order)
    assert [line.status or '' for line in lines.values()] == ['']


def test_left_to_convert_is_remaining_and_nothing_when_none_is_left():
    assert left_to_convert({'active': 5, 'remaining': 3, 'staged': 5, 'precision': 3}) == \
        {'active': 3.0, 'staged': 3.0, 'remaining': 3.0, 'precision': 3}
    assert left_to_convert({'active': 2, 'remaining': 0}) is None
    assert left_to_convert({'active': 2, 'remaining': -1}) is None                    # taken past its quantity
    assert left_to_convert({'active': 2, 'remaining': -1}, even_if_none=True)['active'] == 0
    assert left_to_convert({'active': -2, 'remaining': -2}) == {'active': -2.0, 'staged': -2.0, 'remaining': -2.0}


def test_a_work_order_is_made_through_the_door_as_the_person_acting(order, monkeypatch):
    """L4a-003: the work order, its lines and the order's list of it were written beside the door."""
    from apps.core.models import Contact
    from apps.core.services.door import Actor
    from apps.transactions.models import WorkOrder, WorkOrderLine
    from apps.transactions.services import production_fulfill
    widget = _item('Widget')
    line = _add(order, 1, widget, 2)
    saves, real = [], production_fulfill.save_record

    def spy(actor, data, **kw):
        saves.append((kw['model_key'], actor.user_id))
        return real(actor, data, **kw)
    monkeypatch.setattr(production_fulfill, 'save_record', spy)
    person = Contact.objects.create(email='maker@example.com', role='admin')
    made = production_fulfill.spawn_workorder(Actor(user=person), order.pk)
    assert saves[0] == ('workorder', person.pk) and [m for m, _ in saves] == ['workorder', 'order']
    wo = WorkOrder.objects.get(pk=made['workorder_id'])
    assert (wo.status, wo.parent_model, wo.parent_id, wo.customer_id) == ('planned', 'order', order.pk, order.customer_id)
    built = WorkOrderLine.objects.get(workorder=wo)
    assert (built.line_type, built.item_fk_id, built.refs['source']['order_line_id']) == ('build', widget.pk, line.pk)
    order.refresh_from_db()
    assert order.flow['children'] == [{'type': 'workorder', 'id': wo.pk}]
