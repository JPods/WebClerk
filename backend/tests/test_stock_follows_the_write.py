"""A stock count moves only when a save writes the line's quantity or item: every line type
(Bill, Q410, 2026-12-19; purchase lines first, test_on_order_count.py).

A save that names its fields still recomputes the line's quantity in memory. The door used to post
that figure though the row never took it, and again at every such save.
"""
import pytest
from django.db import transaction

from apps.core.models.pending import Pending
from apps.core.services import unit_of_work as uow
from apps.core.services.door import Actor
from apps.core.services.save import save_record
from apps.products.management.commands.rebuild_commitment_buckets import commitment_gaps
from apps.products.models import Item, Warehouse
from apps.transactions import models as tx
from apps.transactions.models.hard_delete import JournalizedDeleteRefused
from apps.transactions.services.close_transaction import close_transaction

pytestmark = pytest.mark.django_db

#: document → (line model, what one unit on its line does to the item)
TYPES = {
    'quote': ('QuoteLine', {'on_qt': 1}),
    'order': ('OrderLine', {'on_so': 1}),
    'purchase': ('PurchaseLine', {'on_po': 1}),
    'workorder': ('WorkOrderLine', {'on_wo': 1}),
    'invoice': ('InvoiceLine', {'on_in': 1, 'on_hand': -1}),
    'receipt': ('ReceiptLine', {'on_rc': 1, 'on_hand': 1}),
}
HEADERS = {'quote': 'Quote', 'order': 'Order', 'purchase': 'Purchase', 'workorder': 'WorkOrder',
           'invoice': 'Invoice', 'receipt': 'Receipt'}
COMMITMENTS = ('quote', 'order', 'purchase', 'workorder')
BUCKETS = ('on_qt', 'on_so', 'on_po', 'on_wo', 'on_in', 'on_rc', 'on_hand')
OPENING = 100

every_type = pytest.mark.parametrize('kind', TYPES)


def _item(name):
    """An item with 100 on the shelf, in a layer, and its Pending."""
    warehouse, _ = Warehouse.objects.get_or_create(code='MAIN', defaults={'name': 'Main', 'is_active': True})
    item = Item.objects.create(name=name, cost={'standard': 4.0}, quantity={'on_hand': 0, 'allocated': 0, 'available': 0})
    Pending.objects.create(model_name='item', record_id=str(item.pk), purpose='inventory-opening',
                           changes={'on_hand': float(OPENING), 'layer': {'create': {
                               'lot': 'OPENING', 'unit_cost': 4.0, 'warehouse_id': warehouse.pk}}})
    return item


def _line(kind, item, active):
    Line = getattr(tx, TYPES[kind][0])
    header = getattr(tx, HEADERS[kind]).objects.create()
    extra = {'workorder': {'line_type': 'build'},
             'receipt': {'warehouse': Warehouse.objects.get(code='MAIN')}}.get(kind, {})
    line = Line.objects.create(**{kind: header}, item={'item_id': item.pk}, item_fk_id=item.pk,
                               cost={'unit': 4.0}, quantity={'active': active, 'staged': active}, **extra)
    return Line.objects.get(pk=line.pk)


def _moved(item):
    """Every bucket's movement since the opening stock."""
    q = Item.objects.get(pk=item.pk).quantity
    moved = {b: float(q.get(b) or 0) - (OPENING if b == 'on_hand' else 0) for b in BUCKETS}
    return {b: v for b, v in moved.items() if v}


def _holds(kind, qty):
    return {b: float(sign * qty) for b, sign in TYPES[kind][1].items() if qty}


def _posted(item):
    return Pending.objects.filter(model_name='item', record_id=str(item.pk)).count()


def _in_balance(item):
    from apps.core.services.balance_checker import check_inventory
    assert check_inventory(item.pk)[0] == []


@every_type
def test_a_save_of_refs_or_metadata_moves_nothing(kind):
    item = _item('Widget')
    line = _line(kind, item, 10)
    before = _posted(item)
    for fields in (['refs', 'metadata'], ['refs'], ['metadata'], ['cost'], ['status']):
        line = type(line).objects.get(pk=line.pk)
        line.update_keywords()
        line.save(update_fields=fields)
        # the same save on a line whose quantity and item were edited and not named
        line = type(line).objects.get(pk=line.pk)
        line.quantity['active'] = 25
        line.save(update_fields=fields)
        assert type(line).objects.get(pk=line.pk).quantity['active'] == 10
    assert _moved(item) == _holds(kind, 10) and _posted(item) == before
    _in_balance(item)


@pytest.mark.parametrize('kind', COMMITMENTS)
def test_a_stale_remaining_is_not_posted_by_a_save_that_leaves_it(kind):
    """wc_demo purchase line 87: its row says 8 of 10 remain, nothing downstream explains it."""
    item = _item('Widget')
    line = _line(kind, item, 10)
    type(line).objects.filter(pk=line.pk).update(quantity={**line.quantity, 'remaining': 8.0})
    bucket = next(iter(TYPES[kind][1]))
    Item.objects.filter(pk=item.pk).update(quantity={**Item.objects.get(pk=item.pk).quantity, bucket: 8.0})
    for _ in range(3):
        line = type(line).objects.get(pk=line.pk)
        line.update_keywords()
        line.save(update_fields=['refs', 'metadata'])
    assert _moved(item) == _holds(kind, 8) and not commitment_gaps(item.pk)
    type(line).objects.get(pk=line.pk).save()           # the save that writes 10 posts the 2, once
    type(line).objects.get(pk=line.pk).save()
    assert _moved(item) == _holds(kind, 10) and not commitment_gaps(item.pk)


@every_type
@pytest.mark.parametrize('fields', [None, ['quantity']])
def test_a_quantity_change_moves_its_count_once(kind, fields):
    item = _item('Widget')
    line = _line(kind, item, 10)
    before = _posted(item)
    for active in (14, 6):
        line = type(line).objects.get(pk=line.pk)
        line.quantity['active'] = active
        line.save(**({'update_fields': fields} if fields else {}))
        line.save()
        assert _moved(item) == _holds(kind, active)
    assert _posted(item) == before + 2
    _in_balance(item)


@every_type
def test_an_unnamed_edit_is_posted_by_the_save_that_writes_it(kind):
    """Inside a unit of work the line keeps its unsaved edit; the save that writes it posts it all."""
    item = _item('Widget')
    line = _line(kind, item, 10)
    with uow.unit_of_work():
        line.quantity['active'] = 14
        line.save(update_fields=['refs'])
        assert _moved(item) == _holds(kind, 10)
        line.save(update_fields=['quantity'])
        assert _moved(item) == _holds(kind, 14)
    assert _moved(item) == _holds(kind, 14)
    _in_balance(item)


@every_type
def test_an_item_change_moves_both_items(kind):
    item, other = _item('Widget'), _item('Gadget')
    line = _line(kind, item, 10)
    with uow.unit_of_work():
        line.item, line.item_fk_id = {'item_id': other.pk}, other.pk
        line.save(update_fields=['refs'])
        assert (_moved(item), _moved(other)) == (_holds(kind, 10), {})
        line.quantity['active'] = 25                      # edited, not named: the old 10 moves
        line.save(update_fields=['item', 'item_fk'])
        assert (_moved(item), _moved(other)) == ({}, _holds(kind, 10))
    line = type(line).objects.get(pk=line.pk)
    assert line.quantity['active'] == 10
    for i in (item, other):
        _in_balance(i)


@every_type
def test_a_delete_gives_everything_back(kind):
    item = _item('Widget')
    line = _line(kind, item, 10)
    line.update_keywords()
    line.save(update_fields=['refs', 'metadata'])
    if kind == 'receipt':                                 # received goods are corrected by a count
        with pytest.raises(JournalizedDeleteRefused), transaction.atomic():
            line.delete()
        assert _moved(item) == _holds(kind, 10)
    else:
        line.delete()
        assert _moved(item) == {}
    _in_balance(item)


@pytest.mark.parametrize('status', ['complete', 'canceled'])
@pytest.mark.parametrize('kind', COMMITMENTS)
def test_a_closed_document_holds_nothing(kind, status):
    item = _item('Widget')
    line = _line(kind, item, 10)
    close_transaction(kind, line.parent.pk, reason='test', acted_by='test', status=status)
    assert _moved(item) == {}
    line = type(line).objects.get(pk=line.pk)
    line.update_keywords()
    line.save(update_fields=['refs', 'metadata'])
    assert _moved(item) == {}
    _in_balance(item)


@every_type
def test_a_line_saved_through_its_document_posts_its_change_once(kind):
    item = _item('Widget')
    line = _line(kind, item, 10)
    before = _posted(item)
    document = {'model_name': kind, 'id': line.parent.pk}
    save_record(Actor.system(), {**document, 'lines': [{'id': line.pk, 'quantity': {'active': 14}}]})
    assert _moved(item) == _holds(kind, 14) and _posted(item) == before + 1
    save_record(Actor.system(), {**document, 'purpose': 'again'})
    assert _moved(item) == _holds(kind, 14) and _posted(item) == before + 1
    _in_balance(item)


@pytest.mark.parametrize('parent,child,key', [
    ('quote', 'order', 'quote_line_id'), ('order', 'invoice', 'order_line_id'),
    ('purchase', 'receipt', 'purchase_line_id')])
def test_a_child_line_releases_its_parent_by_what_is_written(parent, child, key):
    item = _item('Widget')
    line = _line(parent, item, 10)
    Line = getattr(tx, TYPES[child][0])
    header = getattr(tx, HEADERS[child]).objects.create()
    extra = {'warehouse': Warehouse.objects.get(code='MAIN')} if child == 'receipt' else {}
    made = Line.objects.create(**{child: header}, item={'item_id': item.pk}, item_fk_id=item.pk,
                               cost={'unit': 4.0}, quantity={'active': 4}, refs={'source': {key: line.pk}}, **extra)
    assert _moved(item) == {**_holds(parent, 6), **_holds(child, 4)}
    made = Line.objects.get(pk=made.pk)
    with uow.unit_of_work():
        made.quantity['active'] = 7
        made.save(update_fields=['refs'])
        assert _moved(item) == {**_holds(parent, 6), **_holds(child, 4)}
        made.save(update_fields=['quantity'])
    assert _moved(item) == {**_holds(parent, 3), **_holds(child, 7)}
    _in_balance(item)
