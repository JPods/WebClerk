"""A receipt moves the item's last cost (browser walk 2026-12-31, defect 36).

item.cost.last is "Last receipt unit cost" (Item.COST_SCHEMA_DESC; "what you actually paid last time"), and as
shipped a new line starts from it (company profile inventory.unit_cost_default 'last', price_resolver.resolve_cost).
Nothing wrote it: a receipt moved cost.avg and left cost.last, so a new order, a clone or a re-priced line took the
cost before the receipt until a person typed the field.

It is kept where the average is (inventory_layers.recalc_average_cost), read from the layers that stand: the unit
paid on the newest layer a receipt line made. A receipt canceled or deleted gives it back: to the receipt before it
while one stands, and when none does to the figure the receipt wrote over, which its layer keeps (cost.last_before).
A receipt's cost corrected before it is journalized is its layer's cost; journalizing and unjournalizing move no
layer and so not this. The GL is not touched: cost of goods comes from the layers.
"""
from decimal import Decimal

import pytest

from apps.core.services.balance_checker import check_balances
from apps.core.services.door import Actor
from apps.core.services.save import save_record
from apps.products.models import Item
from apps.products.services.price_resolver import resolve_cost
from tests.test_deficit_fill import _item, _receive, _run

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]


def _cost(item):
    return Item.objects.get(pk=item.pk).cost


def _typed_before(last=3.57):
    """An item as the demo ships one: a last cost on it, and no receipt yet."""
    item = _item('3.57')
    Item.objects.filter(pk=item.pk).update(cost={'avg': 3.57, 'last': last, 'standard': 3.0})
    return item


def _gl():
    from apps.accounts.models import GlJournal
    net = {}
    for row in GlJournal.objects.all():
        net[row.account] = round(net.get(row.account, 0) + float((row.debit or 0) - (row.credit or 0)), 2)
    return {account: amount for account, amount in net.items() if amount}


def _balanced():
    checked = check_balances()
    assert checked['balanced'], [f['message'] for f in checked['findings']]


def test_the_walks_case_a_receipt_at_a_higher_cost_moves_last_and_a_new_line_starts_from_it():
    item = _typed_before()
    assert resolve_cost(item.pk).unit == Decimal('3.57')
    _receive(item, 20, 5.57)                                # purchase of 20 at 5.57, Workflow, To Receipt
    cost = _cost(item)
    assert cost['last'] == 5.57                             # was left at 3.57
    assert cost['avg'] == 5.57 and cost['standard'] == 3.0  # the average as before; standard is a person's
    found = resolve_cost(item.pk)
    assert (found.unit, found.basis) == (Decimal('5.57'), 'last')       # what a new order line, a clone, a re-price takes


def test_a_new_order_line_takes_the_cost_of_the_receipt():
    from apps.orgs.models import Customer
    from apps.transactions.models import Order
    from apps.accounts.models import Term
    Term.objects.get_or_create(ida='N30', defaults={'name': 'N30', 'is_active': True})
    item = _typed_before()
    Item.objects.filter(pk=item.pk).update(security_level=1)
    _receive(item, 20, 5.57)
    buyer = Customer.objects.create(company='Last Cost Buyer')
    made = save_record(Actor.system(), {'customer_id': buyer.pk, 'terms': 'N30',
                                        'lines': [{'item': {'item_id': item.pk}, 'quantity': {'active': 2}, '_dirty': True, '_new': True}]},
                       model_key='order')
    line = Order.objects.get(pk=made.obj.pk).lines.get()
    assert line.cost['unit'] == 5.57


def test_each_receipt_moves_it_and_it_is_the_newest_receipts_not_the_average():
    item = _typed_before()
    _receive(item, 10, 4.0)
    assert _cost(item)['last'] == 4.0
    _receive(item, 10, 6.0)
    cost = _cost(item)
    assert (cost['last'], cost['avg']) == (6.0, 5.0)
    _receive(item, 10, 5.0)                                 # a lower price paid is the last cost too
    assert _cost(item)['last'] == 5.0


def test_it_is_the_unit_paid_after_the_lines_discount():
    from apps.transactions.models import Purchase, PurchaseLine
    from tests.test_deficit_fill import _complete_vendor
    item = _typed_before()
    po = Purchase.objects.create(vendor_id=_complete_vendor().pk, terms='N30')
    pol = PurchaseLine.objects.create(purchase=po, item={'item_id': item.pk, 'description': item.name},
                                      quantity={'active': 10, 'staged': 10}, cost={'unit': 8.0, 'discount_percent': 25, 'precision': 2})
    _run('to_receipt', 'purchase', po.pk, {'lines': [{'line_id': pol.pk}]})
    assert _cost(item)['last'] == 6.0


def test_a_sale_does_not_move_it_and_an_item_never_received_keeps_the_figure_it_has():
    from tests.test_stock_layers_follow_sales import _invoice, _line
    never = _typed_before(last=9.99)
    received = _typed_before()
    _receive(received, 10, 4.0)
    invoice = _invoice()
    _line(invoice, received, 3)                             # consumes the layer: the average is recalculated
    _line(invoice, never, 1)                                # short: nothing was ever received
    assert _cost(received)['last'] == 4.0
    from apps.products.services.inventory.inventory_layers import last_receipt_cost
    assert _cost(never)['last'] == 9.99 and last_receipt_cost(never.pk) is None


@pytest.mark.parametrize('how', ['canceled', 'delete'])
def test_a_receipt_that_is_canceled_or_deleted_gives_the_last_cost_back_to_the_receipt_before_it(how):
    from apps.core.services.delete import delete_record
    item = _typed_before()
    _receive(item, 10, 4.0)
    second = _receive(item, 10, 6.0)
    assert _cost(item)['last'] == 6.0
    _end(second, how)
    cost = _cost(item)
    assert (cost['last'], cost['avg']) == (4.0, 4.0)        # by the same rule the average goes back
    _balanced()


def _end(receipt, how='canceled'):
    from apps.core.services.delete import delete_record
    if how == 'delete':
        delete_record(Actor.system(), 'receipt', receipt.pk)
    else:
        save_record(Actor.system(), {'id': receipt.pk, 'status': how}, model_key='receipt')


def _kept(item):
    """What the item's receipt layers still hold to give back."""
    from apps.products.models import InventoryLayer
    return [layer.cost['last_before'] for layer in InventoryLayer.objects.filter(item_id=item.pk).order_by('pk')
            if 'last_before' in (layer.cost or {})]


@pytest.mark.parametrize('how', ['canceled', 'delete'])
def test_the_only_receipt_ended_gives_the_last_cost_back_as_it_was(how):
    """Bill, 2026-12-29: an unjournalized document that is canceled returns what it acted on "back to their original
    inventory and other transaction states". The receipt wrote 6.00 over 3.57; ended, the item's last cost is 3.57."""
    from apps.products.services.inventory.inventory_layers import last_receipt_cost
    item = _typed_before()
    receipt = _receive(item, 10, 6.0)
    assert _cost(item)['last'] == 6.0 and _kept(item) == [3.57]
    _end(receipt, how)
    assert last_receipt_cost(item.pk) is None
    assert _cost(item)['last'] == 3.57 and _kept(item) == []
    assert resolve_cost(item.pk).unit == Decimal('3.57')
    _balanced()


def test_an_item_with_no_last_cost_has_none_again_and_a_line_is_not_costed_from_a_receipt_that_ended():
    item = _item('0')
    Item.objects.filter(pk=item.pk).update(cost={'avg': None, 'last': None, 'standard': None})
    receipt = _receive(item, 5, 10.0)
    assert _cost(item)['last'] == 10.0
    _end(receipt)
    assert _cost(item)['last'] is None
    assert resolve_cost(item.pk).unit == 0
    _balanced()


def test_every_receipt_ended_in_any_order_it_is_the_figure_before_the_first():
    item = _typed_before()
    first, second, third = _receive(item, 10, 4.0), _receive(item, 10, 6.0), _receive(item, 10, 6.0)   # the same price twice
    assert _kept(item) == [3.57, 4.0, 6.0]
    _end(first)                                             # the newest stands: nothing moves
    assert _cost(item)['last'] == 6.0
    _end(third)
    assert _cost(item)['last'] == 6.0                       # the second's
    _end(second, 'delete')
    assert _cost(item)['last'] == 3.57 and _kept(item) == []


def _type(item, figure):
    """A person types the item's last cost."""
    Item.objects.filter(pk=item.pk).update(cost={**_cost(item), 'last': figure})


def _sell(item, quantity):
    from tests.test_stock_layers_follow_sales import _invoice, _line
    invoice = _invoice()
    return invoice, _line(invoice, item, quantity)


# ── Bill, Q907: "We offer the last cost, but if the user overrides, we accept." ──

def test_a_figure_typed_after_the_receipt_holds_through_a_sale_a_recalculation_and_a_journal():
    from apps.products.services.inventory.inventory_layers import recalc_average_cost
    item = _typed_before()
    receipt = _receive(item, 10, 6.0)
    assert _cost(item)['last'] == 6.0                       # offered
    _type(item, 8.0)
    _sell(item, 3)                                          # a stock change
    assert _cost(item)['last'] == 8.0
    recalc_average_cost(item.pk)
    assert _cost(item)['last'] == 8.0
    assert _run('journalize', 'receipt', receipt.pk).get('created')
    assert _cost(item)['last'] == 8.0
    assert resolve_cost(item.pk).unit == Decimal('8')
    _balanced()


def test_a_newer_receipt_offers_again_and_ended_gives_the_typed_figure_back():
    item = _typed_before()
    _receive(item, 10, 6.0)
    _type(item, 8.0)
    newer = _receive(item, 10, 7.0)
    assert _cost(item)['last'] == 7.0 and 8.0 in _kept(item)
    _end(newer)
    assert _cost(item)['last'] == 8.0                       # the person's figure, not the first receipt's 6.00


@pytest.mark.parametrize('how', ['canceled', 'delete'])
def test_ending_the_receipt_whose_price_was_typed_over_leaves_the_typed_figure(how):
    item = _typed_before()
    receipt = _receive(item, 10, 6.0)
    _type(item, 8.0)
    _end(receipt, how)
    assert _cost(item)['last'] == 8.0 and _kept(item) == []
    _balanced()


def test_a_figure_typed_between_receipts_is_what_the_next_one_gives_back():
    item = _typed_before()
    _end(_receive(item, 10, 6.0))                           # 3.57 again
    _type(item, 9.0)
    second = _receive(item, 10, 6.0)
    assert _cost(item)['last'] == 6.0 and _kept(item) == [9.0]
    _end(second)
    assert _cost(item)['last'] == 9.0                       # what it wrote over, not the 3.57 of long ago


def test_a_receipts_cost_corrected_leaves_a_typed_figure_and_follows_its_own():
    item = _typed_before()
    receipt = _receive(item, 10, 6.0)
    line = receipt.lines.get()
    _type(item, 8.0)
    save_record(Actor.system(), {'id': receipt.pk, 'lines': [{'id': line.pk, '_dirty': True, 'cost': {'unit': 6.5}}]}, model_key='receipt')
    assert _cost(item)['last'] == 8.0


def test_a_new_line_is_offered_the_items_last_cost_and_a_cost_typed_on_the_line_is_kept():
    from apps.accounts.models import Term
    from apps.orgs.models import Customer
    from apps.transactions.models import Order
    Term.objects.get_or_create(ida='N30', defaults={'name': 'N30', 'is_active': True})
    item = _typed_before()
    Item.objects.filter(pk=item.pk).update(security_level=1)
    _receive(item, 20, 5.57)
    buyer = Customer.objects.create(company='Typed Cost Buyer')
    made = save_record(Actor.system(), {'customer_id': buyer.pk, 'terms': 'N30', 'lines': [
        {'item': {'item_id': item.pk}, 'quantity': {'active': 2}, '_dirty': True, '_new': True},
        {'item': {'item_id': item.pk}, 'quantity': {'active': 2}, 'cost': {'unit': 4.25}, '_dirty': True, '_new': True}]}, model_key='order')
    offered, typed = Order.objects.get(pk=made.obj.pk).lines.order_by('line_number', 'pk')
    assert (offered.cost['unit'], typed.cost['unit']) == (5.57, 4.25)
    save_record(Actor.system(), {'id': made.obj.pk, 'lines': [{'id': typed.pk, '_dirty': True, 'quantity': {'active': 3}},
                                                           {'id': offered.pk, '_dirty': True, 'cost': {'unit': 5.0}}]}, model_key='order')
    offered.refresh_from_db(), typed.refresh_from_db()
    assert (offered.cost['unit'], typed.cost['unit']) == (5.0, 4.25)       # saved again, and typed after: each kept
    _type(item, 9.0)                                                       # the item's figure moves: the lines do not
    save_record(Actor.system(), {'id': made.obj.pk, 'lines': [{'id': typed.pk, '_dirty': True, 'quantity': {'active': 4}}]}, model_key='order')
    typed.refresh_from_db()
    assert typed.cost['unit'] == 4.25


def test_a_canceled_receipt_set_back_is_the_last_cost_again_and_can_be_ended_again():
    item = _typed_before()
    receipt = _receive(item, 10, 6.0)
    _end(receipt)
    assert _cost(item)['last'] == 3.57
    _end(receipt, 'released')
    assert _cost(item)['last'] == 6.0 and _kept(item) == [3.57]
    _end(receipt)
    assert _cost(item)['last'] == 3.57
    _balanced()


def test_a_corrected_cost_then_canceled_still_goes_back():
    item = _typed_before()
    receipt = _receive(item, 10, 6.0)
    line = receipt.lines.get()
    save_record(Actor.system(), {'id': receipt.pk, 'lines': [{'id': line.pk, '_dirty': True, 'cost': {'unit': 6.5}}]}, model_key='receipt')
    assert _cost(item)['last'] == 6.5 and _kept(item) == [3.57]
    _end(receipt)
    assert _cost(item)['last'] == 3.57


def test_the_layers_definition_says_what_it_keeps():
    from apps.core.services.save_envelope import validate_envelope  # noqa: F401
    from apps.products.models import InventoryLayer
    from apps.products.models.inventory_layer_pydantic import InventoryLayerCost
    item = _typed_before()
    _receive(item, 10, 6.0)
    layer = InventoryLayer.objects.get(item_id=item.pk)
    assert InventoryLayerCost.model_validate(layer.cost).last_before == 3.57
    assert InventoryLayerCost.model_validate({k: v for k, v in layer.cost.items() if k != 'last_before'}).last_before is None


def test_a_receipts_cost_corrected_before_it_is_journalized_is_the_last_cost():
    item = _typed_before()
    receipt = _receive(item, 10, 6.0)
    line = receipt.lines.get()
    save_record(Actor.system(), {'id': receipt.pk, 'lines': [{'id': line.pk, '_dirty': True, 'cost': {'unit': 6.5}}]}, model_key='receipt')
    assert _cost(item)['last'] == 6.5


def test_journalizing_and_unjournalizing_the_receipt_move_neither_the_last_cost_nor_the_books_out_of_balance():
    item = _typed_before()
    receipt = _receive(item, 20, 5.57)
    assert _cost(item)['last'] == 5.57
    assert _run('journalize', 'receipt', receipt.pk).get('created')
    posted = _gl()
    assert posted and _cost(item)['last'] == 5.57
    _balanced()
    _run('unjournalize', 'receipt', receipt.pk, {'reason': 'journalized by mistake'})
    assert _gl() == {} and _cost(item)['last'] == 5.57      # the goods are still here at that price
    _balanced()
    assert _run('journalize', 'receipt', receipt.pk).get('created')
    assert _gl() == posted                                  # the same figures as before the last cost was kept
    _balanced()


def test_the_gl_of_a_sale_after_the_receipt_is_the_layers_cost_whatever_the_last_cost_is():
    from apps.accounts.services.journalize import journalize_invoice
    from tests.test_deficit_fill import COGS, _net
    from tests.test_stock_layers_follow_sales import _invoice, _line
    item = _typed_before()
    _receive(item, 10, 4.0)
    _receive(item, 10, 6.0)
    invoice = _invoice()
    _line(invoice, item, 3)
    assert journalize_invoice(invoice.pk).get('created')
    assert _net(COGS, ('invoice', invoice.pk)) == 12.0      # 3 from the first layer at 4.00 (FIFO), not at last 6.00
    _balanced()
