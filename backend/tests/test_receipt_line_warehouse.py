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
