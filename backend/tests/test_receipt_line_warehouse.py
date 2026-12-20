"""A line added by hand to a receipt says where its goods land (Bill, 2026-12-20, Q413).

The screen starts it at the warehouse of the receipt's other lines (lineHelpers.otherLinesWarehouse);
the save refuses one that names none, in words a person can act on.
"""
import pytest

from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.products.models import Item, Warehouse
from apps.transactions.models import Receipt, ReceiptLine

pytestmark = pytest.mark.django_db


@pytest.fixture
def receipt():
    from apps.accounts.models import Term
    from apps.orgs.models import Vendor
    Term.objects.get_or_create(ida='N30', defaults={'name': 'N30', 'is_active': True})
    return Receipt.objects.create(vendor_id=Vendor.objects.create(company='Dock Vendor').pk, terms='N30')


def _item(name='Widget', **flags):
    item = Item.objects.create(name=name, quantity={'on_hand': 0})
    if flags:
        Item.objects.filter(pk=item.pk).update(flags={**(item.flags or {}), **flags})
    return Item.objects.get(pk=item.pk)


def _save(receipt, *lines):
    save_record(Actor.system(), {'model_name': 'receipt', 'id': receipt.pk, 'lines': list(lines)})
    return list(ReceiptLine.objects.filter(receipt=receipt).order_by('pk'))


def _new(item, qty=3, **fields):
    return {'id': -1, 'item': {'item_id': item.pk}, 'quantity': {'active': qty}, 'cost': {'unit': 4},
            '_dirty': True, **fields}


def test_a_new_line_lands_in_the_warehouse_it_names(receipt):
    here, there = (Warehouse.objects.create(code=c, name=c) for c in ('HERE', 'THERE'))
    first, second = _item('A'), _item('B')
    _save(receipt, _new(first, warehouse=here.pk))
    lines = _save(receipt, _new(second, warehouse=there.pk))        # the person changed it
    assert [line.warehouse_id for line in lines] == [here.pk, there.pk]
    assert [line.inventory_layer.warehouse_id for line in lines] == [here.pk, there.pk]


@pytest.mark.parametrize('qty', [3, 0])
def test_a_new_line_with_no_warehouse_is_refused_in_words_and_nothing_is_saved(receipt, qty):
    """None is guessed, though the receipt's other line names one: the person sees what they save."""
    here = Warehouse.objects.create(code='HERE', name='Here')
    first, item = _item('A'), _item('B')
    _save(receipt, _new(first, warehouse=here.pk))
    with pytest.raises(Refused) as e:
        _save(receipt, _new(item, qty))
    assert e.value.code == 'line_warehouse_required'
    assert 'has no warehouse. Pick the one its goods land in, then save.' in str(e.value)
    assert item.ida in str(e.value)
    item.refresh_from_db()
    assert ReceiptLine.objects.filter(receipt=receipt).count() == 1 and not item.quantity.get('on_hand')


def test_an_item_that_holds_no_stock_needs_no_warehouse(receipt):
    freight = _item('Freight', not_tracked=True)
    assert freight.is_not_tracked
    line, = _save(receipt, _new(freight, 1))
    assert line.warehouse_id is None and line.inventory_layer_id is None


def test_saved_again_and_corrected_the_line_stays_in_its_warehouse(receipt):
    here = Warehouse.objects.create(code='HERE', name='Here')
    item = _item()
    line, = _save(receipt, _new(item, 3, warehouse=here.pk))
    layer = line.inventory_layer_id
    for qty in (3, 3, 2):
        line, = _save(receipt, {'id': line.pk, 'quantity': {'active': qty}, '_dirty': True})
        item.refresh_from_db()
        assert (line.warehouse_id, line.inventory_layer_id, item.quantity['on_hand']) == (here.pk, layer, qty)


def test_a_new_line_marked_deleted_is_not_asked_for_a_warehouse(receipt):
    assert _save(receipt, _new(_item(), _delete=True)) == []


def _two(receipt):
    here, there = (Warehouse.objects.create(code=c, name=c) for c in ('HERE', 'THERE'))
    return here, there


@pytest.mark.parametrize('field', ['warehouse', 'warehouse_id'])
@pytest.mark.parametrize('to_none', [False, True])
def test_a_received_lines_warehouse_is_not_changed(receipt, field, to_none):
    """The screen refuses it; so does the server, and nothing moves."""
    here, there = _two(receipt)
    item = _item()
    line, = _save(receipt, _new(item, 3, warehouse=here.pk))
    with pytest.raises(Refused) as e:
        _save(receipt, {'id': line.pk, field: None if to_none else there.pk, '_dirty': True})
    assert (e.value.status, e.value.code) == (409, 'line_already_received')
    assert 'already in warehouse HERE' in str(e.value)
    assert 'set received to 0 and add a new line there' in str(e.value)
    line.refresh_from_db()
    item.refresh_from_db()
    assert (line.warehouse_id, line.inventory_layer.warehouse_id, item.quantity['on_hand']) == (here.pk, here.pk, 3)


def test_the_same_warehouse_sent_again_is_no_change(receipt):
    here, _ = _two(receipt)
    line, = _save(receipt, _new(_item(), 3, warehouse=here.pk))
    for sent in (here.pk, str(here.pk)):
        line, = _save(receipt, {'id': line.pk, 'warehouse': sent, 'quantity': {'active': 2}, '_dirty': True})
        assert (line.warehouse_id, line.qty_received) == (here.pk, 2)


def test_what_the_message_says_to_do_works(receipt):
    here, there = _two(receipt)
    item = _item()
    line, = _save(receipt, _new(item, 3, warehouse=here.pk))
    old, new = _save(receipt, {'id': line.pk, 'quantity': {'active': 0}, '_dirty': True},
                     _new(item, 3, warehouse=there.pk))
    item.refresh_from_db()
    assert (old.qty_received, new.inventory_layer.warehouse_id, item.quantity['on_hand']) == (0, there.pk, 3)


def test_a_line_with_nothing_received_yet_takes_another_warehouse(receipt):
    here, there = _two(receipt)
    line, = _save(receipt, _new(_item(), 0, warehouse=here.pk))
    line, = _save(receipt, {'id': line.pk, 'warehouse': there.pk, '_dirty': True})
    assert line.warehouse_id == there.pk
    line, = _save(receipt, {'id': line.pk, 'quantity': {'active': 4}, '_dirty': True})
    assert line.inventory_layer.warehouse_id == there.pk


def test_goods_received_but_still_waiting_to_post_stay_too(receipt):
    here, there = _two(receipt)
    line, = _save(receipt, _new(_item(), 3, warehouse=here.pk))
    ReceiptLine.objects.filter(pk=line.pk).update(inventory_layer=None)     # its Pending has not applied
    with pytest.raises(Refused, match='already in warehouse HERE'):
        _save(receipt, {'id': line.pk, 'warehouse': there.pk, '_dirty': True})
