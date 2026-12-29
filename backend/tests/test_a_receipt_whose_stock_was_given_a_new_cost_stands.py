"""Bill, Q862 (2026-12-29), asked whether a receipt may still be re-costed or canceled after an inventory adjustment has given its
stock a new cost: no. Review of merged12, S7: the receipt line still names the layer the adjustment emptied, so (a) canceling the
receipt was refused for the wrong reason ("have since left (sold, used or scrapped)"), and (b) a cost change on the receipt re-cost
that empty layer: the receipt then posted at the changed cost while the stock sat in the adjustment's layer at the restated cost, and
the GL's inventory and the layers parted by quantity x the change. Both are refused, naming the adjustment and what to do."""
import pytest

from apps.core.services.balance_checker import check_balances
from apps.core.services.delete import delete_record
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.products.models.inventory_layer import InventoryLayer
from apps.transactions.models import Receipt
from tests.test_inventory_adjustment import INVENTORY, adjustment, clean, finish
from tests.test_receipt_journal import _net, _received_receipt, _run

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]


def _restated():
    """10 received at 4.00, not journalized; an adjustment gives them a new cost of 5.00."""
    item, receipt = _received_receipt(qty=10)
    wo = adjustment((item, {'new_cost': 5}))
    finish(wo)
    return item, receipt, wo


def _refused(act, code):
    with pytest.raises(Refused) as refused:
        act()
    assert (refused.value.status, refused.value.code) == (409, code), refused.value.message
    return refused.value.message


def _layers(item):
    return [(float(l.remaining_qty()), float(l.cost['landed'])) for l in InventoryLayer.objects.filter(item=item).order_by('pk')]


@pytest.mark.parametrize('how', ['canceled', 'void', 'delete_record'])
def test_it_is_not_canceled_and_the_refusal_names_the_adjustment(how):
    item, receipt, wo = _restated()
    actor = Actor.system()
    end = ((lambda: delete_record(actor, 'receipt', receipt.pk)) if how == 'delete_record'
           else (lambda: save_record(actor, {'id': receipt.pk, 'status': how}, model_key='receipt')))
    said = _refused(end, 'cannot_go_back')
    assert f'inventory adjustment {wo.ida or wo.pk}' in said and 'new cost' in said and 'another inventory adjustment' in said
    assert 'have since left' not in said and 'sold, used or scrapped' not in said
    assert Receipt.objects.get(pk=receipt.pk).status == receipt.status and _layers(item) == [(0, 4), (10, 5)]


def test_its_cost_is_not_changed_and_the_refusal_names_the_adjustment():
    item, receipt, wo = _restated()
    line = receipt.lines.get()
    said = _refused(lambda: save_record(Actor.system(), {'id': receipt.pk, 'lines': [{'id': line.pk, '_dirty': True, 'cost': {'unit': 7}}]},
                                        model_key='receipt'), 'cost_restated')
    assert f'inventory adjustment {wo.ida or wo.pk}' in said and 'another inventory adjustment' in said
    line.refresh_from_db()
    assert float(line.cost['unit']) == 4 and _layers(item) == [(0, 4), (10, 5)]
    # The receipt posts what it received at what it received it for, and the GL holds what the layers do: 40 + 10 = 10 x 5.
    _run('journalize', 'receipt', receipt.pk)
    assert _net(receipt, INVENTORY) == 40.0
    clean(item)


def test_a_freight_charge_added_after_the_new_cost_is_refused_too():
    """Freight spread on the receipt would land on the layer: the same re-cost by another way."""
    item, receipt, wo = _restated()

    def add_freight():
        save_record(Actor.system(), {'id': receipt.pk, 'allocations': {'freight': 10}}, model_key='receipt')
        _run('spread', 'receipt', receipt.pk)
    said = _refused(add_freight, 'cost_restated')
    assert f'inventory adjustment {wo.ida or wo.pk}' in said and _layers(item) == [(0, 4), (10, 5)]


def test_a_receipt_no_adjustment_touched_is_still_re_cost_and_canceled():
    item, receipt = _received_receipt(qty=10)
    line = receipt.lines.get()
    save_record(Actor.system(), {'id': receipt.pk, 'lines': [{'id': line.pk, '_dirty': True, 'cost': {'unit': 7}}]}, model_key='receipt')
    assert _layers(item) == [(10, 7)]
    save_record(Actor.system(), {'id': receipt.pk, 'status': 'canceled'}, model_key='receipt')
    assert _layers(item) == [(0, 7)]
    assert check_balances(scope=('inventory', 'pending'), item_id=item.pk)['balanced']
