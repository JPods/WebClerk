"""An item's on-order count is what its open purchase lines still have to come, and it moves only
when a save writes the line's quantity (Bill, 2026-12-19, Q409).

Found when update_keywords re-saved every purchase line naming only refs and metadata: a line stored
with remaining 20 of 24 recomputed 24 in memory, kept 20 in its row, and posted +4 to on_po.
"""
import pytest

from apps.core.models.pending import Pending
from apps.core.services import unit_of_work as uow
from apps.products.management.commands.rebuild_commitment_buckets import commitment_gaps
from apps.products.models import Item, Warehouse
from apps.transactions.models import Purchase, PurchaseLine, Receipt, ReceiptLine
from apps.transactions.services.close_transaction import close_transaction

pytestmark = pytest.mark.django_db


@pytest.fixture
def item():
    Warehouse.objects.get_or_create(code='MAIN', defaults={'name': 'Main', 'is_active': True})
    return Item.objects.create(name='Widget', quantity={'on_hand': 0, 'on_po': 0, 'on_rc': 0,
                                                        'allocated': 0, 'available': 0})


def _buy(item, active):
    po = Purchase.objects.create()
    return PurchaseLine.objects.create(purchase=po, item={'item_id': item.pk}, cost={'unit': 4.0},
                                       quantity={'active': active, 'staged': active})


def _receive(line, item, qty):
    receipt = Receipt.objects.create(parent_model='purchase', parent_id=line.purchase_id)
    return ReceiptLine.objects.create(receipt=receipt, warehouse=Warehouse.objects.get(code='MAIN'), item={'item_id': item.pk}, cost={'unit': 4.0},
                                      quantity={'active': qty, 'staged': qty},
                                      refs={'source': {'purchase_line_id': line.pk}})


def _on_po(item):
    return Item.objects.get(pk=item.pk).quantity['on_po']


def _refresh_keywords(record):
    """What update_keywords does to every record."""
    record.update_keywords()
    record.save(update_fields=['refs', 'metadata'])


def _stale(line, remaining):
    """A stored remaining its receipts do not explain, and the count that agrees with it
    (wc_demo purchase line 87: 20 of 24, nothing received)."""
    quantity = {**PurchaseLine.objects.get(pk=line.pk).quantity, 'remaining': remaining}
    PurchaseLine.objects.filter(pk=line.pk).update(quantity=quantity)
    item = Item.objects.get(pk=line.item['item_id'])
    Item.objects.filter(pk=item.pk).update(quantity={**item.quantity, 'on_po': remaining})


def test_a_partly_received_line_counts_what_remains(item):
    line = _buy(item, 24)
    assert _on_po(item) == 24
    _receive(line, item, 4)
    assert PurchaseLine.objects.get(pk=line.pk).quantity['remaining'] == 20
    assert _on_po(item) == 20
    assert not commitment_gaps(item.pk)


def test_saving_the_item_or_the_line_again_does_not_change_the_count(item):
    line = _buy(item, 24)
    _receive(line, item, 4)
    written = Pending.objects.filter(record_id=str(item.pk)).count()
    Item.objects.get(pk=item.pk).save()
    _refresh_keywords(Item.objects.get(pk=item.pk))
    PurchaseLine.objects.get(pk=line.pk).save()
    _refresh_keywords(PurchaseLine.objects.get(pk=line.pk))
    assert _on_po(item) == 20
    assert Pending.objects.filter(record_id=str(item.pk)).count() == written


def test_a_save_that_does_not_write_the_quantity_moves_nothing_however_often(item):
    line = _buy(item, 24)
    _stale(line, 20.0)
    for _ in range(3):
        _refresh_keywords(PurchaseLine.objects.get(pk=line.pk))
        assert PurchaseLine.objects.get(pk=line.pk).quantity['remaining'] == 20
        assert _on_po(item) == 20
    assert not commitment_gaps(item.pk)


def test_the_save_that_writes_the_quantity_posts_the_whole_change(item):
    """Inside a unit of work the line keeps its unsaved edit, so the partial save must leave its
    "before" alone for the save that writes the quantity to see the difference."""
    line = _buy(item, 24)
    line = PurchaseLine.objects.get(pk=line.pk)
    line.quantity['active'] = 30
    with uow.unit_of_work():
        line.save(update_fields=['refs'])
        assert _on_po(item) == 24
        line.save(update_fields=['quantity'])
    assert PurchaseLine.objects.get(pk=line.pk).quantity['remaining'] == 30
    assert _on_po(item) == 30
    assert not commitment_gaps(item.pk)


def test_an_item_change_moves_the_count_when_it_is_written(item):
    other = Item.objects.create(name='Gadget', quantity={'on_hand': 0, 'on_po': 0, 'allocated': 0})
    line = PurchaseLine.objects.get(pk=_buy(item, 24).pk)
    line.item = {'item_id': other.pk}
    line.item_fk_id = other.pk
    with uow.unit_of_work():
        line.save(update_fields=['refs'])
        assert (_on_po(item), _on_po(other)) == (24, 0)
        line.save(update_fields=['item', 'item_fk'])
    assert (_on_po(item), _on_po(other)) == (0, 24)


@pytest.mark.parametrize('status', ['complete', 'canceled'])
def test_a_closed_purchase_counts_nothing_and_stays_so(item, status):
    """One with goods in is closed as complete: it is not canceled while its receipt stands (Q834)."""
    line = _buy(item, 24)
    if status == 'complete':
        _receive(line, item, 4)
    close_transaction('purchase', line.purchase_id, reason='test', acted_by='test', status=status)
    assert _on_po(item) == 0
    _refresh_keywords(PurchaseLine.objects.get(pk=line.pk))
    _refresh_keywords(Purchase.objects.get(pk=line.purchase_id))
    Item.objects.get(pk=item.pk).save()
    assert _on_po(item) == 0
    assert not commitment_gaps(item.pk)


def test_a_deleted_line_gives_back_what_it_held(item):
    line = _buy(item, 24)
    _stale(line, 20.0)
    line = PurchaseLine.objects.get(pk=line.pk)
    _refresh_keywords(line)
    line.delete()
    assert _on_po(item) == 0
