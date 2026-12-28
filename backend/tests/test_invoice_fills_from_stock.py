"""Order → invoice takes what the order has left, up to what is in stock (Bill, 2026-11-13).

With R = the order line's remaining and H = the item's stock: the invoice takes min(R, max(H, 0))
and R less that stays on the order line. Stock is counted down in line order. A credit line (a
negative quantity) goes whole, and so does a line whose item holds no stock. The invoice line keeps
what was asked as ``staged``: staged − active is what did not ship. Nobody is asked for quantities.
"""
import pytest

from apps.core.services.door import Refused
from apps.transactions.models import InvoiceLine, Order, OrderLine
from apps.transactions.services.convert.convert import convert_order_to_invoice
from tests.test_stock_layers_follow_sales import _stocked

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]


def _order(*lines):
    from apps.orgs.models import OrgBase
    buyer = OrgBase.objects.create(company='Buyer', org_type='customer', is_active=True)
    order = Order.objects.create(status='confirmed', customer_id=buyer.pk, finance={'sales_tax_rate': 0})
    made = [OrderLine.objects.create(
        order=order, item={'item_id': item.pk, 'id_num': item.pk, 'description': item.name},
        quantity={'active': qty}, price={'unit': 10, 'precision': 2}, cost={'unit': 0})
        for item, qty in lines]
    return order, made


def _invoiced(result):
    return {l.parent_line_id: l for l in InvoiceLine.objects.filter(invoice_id=result['invoice_id'])}


def test_enough_in_stock_invoices_all_that_is_left():
    item, _ = _stocked()                                   # 15 on hand
    order, (line,) = _order((item, 6))
    result = convert_order_to_invoice(order.pk)
    assert _invoiced(result)[line.pk].quantity['active'] == 6
    line.refresh_from_db()
    assert line.quantity['remaining'] == 0
    assert not any('Not everything shipped' in m for m in result['messages'])


def test_short_stock_invoices_what_there_is_and_the_rest_stays_on_the_order():
    item, _ = _stocked(layers=((4, '1.00'),))              # 4 on hand
    order, (line,) = _order((item, 10))
    result = convert_order_to_invoice(order.pk)
    quantity = _invoiced(result)[line.pk].quantity
    assert (quantity['active'], quantity['staged']) == (4, 10)   # 6 did not ship
    line.refresh_from_db()
    assert line.quantity['remaining'] == 6
    item.refresh_from_db()
    assert item.quantity['on_hand'] == 0
    assert any('4 of 10 invoiced, 6 stays on the order' in m for m in result['messages'])


def test_two_lines_of_one_item_do_not_both_take_the_stock():
    item, _ = _stocked(layers=((5, '1.00'),))              # 5 on hand
    order, (first, second) = _order((item, 3), (item, 4))
    result = convert_order_to_invoice(order.pk)
    lines = _invoiced(result)
    assert lines[first.pk].quantity['active'] == 3
    assert lines[second.pk].quantity['active'] == 2
    second.refresh_from_db()
    assert second.quantity['remaining'] == 2


def test_a_line_with_nothing_in_stock_is_left_out_and_named():
    stocked, _ = _stocked(layers=((5, '1.00'),))
    from apps.products.models import Item
    empty = Item.objects.create(name='Gone', sku='GONE', quantity={'on_hand': 0, 'allocated': 0, 'available': 0})
    order, (has, has_not) = _order((stocked, 2), (empty, 3))
    result = convert_order_to_invoice(order.pk)
    assert set(_invoiced(result)) == {has.pk}
    has_not.refresh_from_db()
    assert has_not.quantity['remaining'] == 3
    assert any('GONE: 0 of 3 invoiced' in m for m in result['messages'])


def test_stock_below_zero_counts_as_none():
    from apps.products.models import Item
    item = Item.objects.create(name='Owed', sku='OWED', quantity={'on_hand': -2, 'allocated': 0, 'available': -2})
    order, (line,) = _order((item, 3))
    with pytest.raises(Refused) as refused:
        convert_order_to_invoice(order.pk)
    assert refused.value.code == 'nothing_in_stock'
    line.refresh_from_db()
    assert line.quantity['remaining'] == 3


def test_the_person_may_take_stock_below_zero():
    """Bill, 2026-12-17: "even stocking items can be invoiced to drive inventories negative. We
    warn, not police." beyond_stock invoices whole; naming a line and its qty does too."""
    from apps.transactions.services.convert.convert import convert_record, _system, _take_named
    item, _ = _stocked(layers=((4, '1.00'),))              # 4 on hand
    order, (line,) = _order((item, 10))
    result = convert_record(_system(), 'order', order.pk, 'invoice', beyond_stock=True)
    assert _invoiced(result)[line.pk].quantity['active'] == 10
    item.refresh_from_db()
    assert item.quantity['on_hand'] == -6
    assert any('its stock is now -6' in m for m in result['messages'])

    order, (line,) = _order((item, 2))                     # nothing left at all
    result = convert_record(_system(), 'order', order.pk, 'invoice',
                            take=_take_named([{'line_id': line.pk, 'qty': 2}], 'order'))
    assert _invoiced(result)[line.pk].quantity['active'] == 2
    item.refresh_from_db()
    assert item.quantity['on_hand'] == -8


def test_the_default_is_what_is_there_and_raising_the_quantity_overrides_it():
    """Bill, 2026-12-17 (Q278): "Bill what is there, but allow the user to override"."""
    from apps.core.services.save import save_record
    from apps.transactions.services.convert.convert import _system
    item, _ = _stocked(layers=((4, '1.00'),))              # 4 on hand
    order, (line,) = _order((item, 10))
    result = convert_order_to_invoice(order.pk)
    billed = _invoiced(result)[line.pk]
    assert billed.quantity['active'] == 4

    def save(active):
        return save_record(_system(), {'id': result['invoice_id'], 'lines': [
            {'id': billed.pk, '_dirty': True, 'quantity': {**billed.quantity, 'active': active}}]}, model_key='invoice')
    saved = save(10)
    item.refresh_from_db()
    line.refresh_from_db()
    assert (item.quantity['on_hand'], line.quantity['remaining']) == (-6, 0)
    assert any('had 0 available and this invoice takes 6: its stock is now -6' in m for m in saved.messages)
    assert not any('its stock is now' in m for m in save(10).messages)      # nothing more is taken
    assert not any('its stock is now' in m for m in save(5).messages)       # stock comes back


def test_an_invoice_past_stock_still_journalizes():
    from apps.accounts.models import GlJournal
    from apps.core.services.verbs import run_command
    from apps.transactions.services.convert.convert import convert_record, _system
    item, _ = _stocked(layers=((4, '1.00'),))
    order, _lines = _order((item, 10))
    result = convert_record(_system(), 'order', order.pk, 'invoice', beyond_stock=True)
    from apps.transactions.models import Invoice
    Invoice.objects.filter(pk=result['invoice_id']).update(terms='N30', status='released')     # it is born planned
    run_command(_system(), 'journalize', 'invoice', result['invoice_id'], {})
    rows = GlJournal.objects.filter(source_model='invoice', source_id=result['invoice_id'])
    assert rows.exists()
    assert sum(float(r.debit or 0) for r in rows) == sum(float(r.credit or 0) for r in rows)


def test_a_credit_line_goes_whole_and_adds_to_stock():
    item, _ = _stocked(layers=((1, '1.00'),))              # 1 on hand
    order, (line,) = _order((item, -4))
    result = convert_order_to_invoice(order.pk)
    assert _invoiced(result)[line.pk].quantity['active'] == -4
    item.refresh_from_db()
    assert item.quantity['on_hand'] == 5
    line.refresh_from_db()
    assert line.quantity['remaining'] == 0
