"""A credit memo returns goods to stock at the cost the invoice took out (Bill, 2026-12-30, Q884: "yes").

Browser pass m21, defect 7, entry J1: 4 of AF-3009 invoiced and journalized (inventory 19.08, 4.77 each), receipts
then moved the item's average to 4.9725, and the memo brought the 4 back at that average (19.89). Each entry
balanced, and 0.81 was left on 1200-inventory and 5000-cost_of_goods_sold with no goods to show for it.

A memo line that names what it credits brings the goods back at what that sale took them out at: per unit, for the
quantity credited, each layer's part in proportion. It names it two ways: made by Workflow, Credit Memo on the invoice
(invoice~credit_memo; Bill, Q897), by the invoice line it credits; made from the order (To Invoice again, the quantity made negative), by the order
line, whose other invoice lines it credits. A bare memo names neither and comes back at the average, as before.
Every stock change here is a line saved through the door, applied by its Pending.
"""
from decimal import Decimal

import pytest

from apps.core.services.door import Actor
from apps.core.services.save import save_record
from apps.core.services.verbs import run_command
from tests.test_deficit_fill import _item, _layer_value, _receive, _run
from tests.test_stock_layers_follow_sales import _consumed, _invoice, _line, _on_hand, _set, _stocked

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]

COGS, INVENTORY = '5000-cost_of_goods_sold', '1200-inventory'


def _gl(account, *invoices):
    from apps.accounts.models import GlJournal
    rows = GlJournal.objects.filter(account=account)
    if invoices:
        rows = rows.filter(source_model__startswith='invoice', source_id__in=[i.pk for i in invoices])
    return round(sum(float((r.debit or 0) - (r.credit or 0)) for r in rows), 2)


def _books_agree():
    """The balance check's own answer on inventory: GL inventory, with no finding."""
    from apps.core.services.balance_checker import check_gl_inventory
    findings, checked = check_gl_inventory()
    assert not findings, [f['message'] for f in findings]
    return checked['gl_inventory']


def _journalize(invoice):
    from apps.transactions.models import Invoice
    Invoice.objects.filter(pk=invoice.pk).update(status='released')
    return _run('journalize', 'invoice', invoice.pk)


def _terms():
    from apps.accounts.models import Term
    Term.objects.get_or_create(ida='N30', defaults={'name': 'N30', 'is_active': True})


def _sold(item, qty, **header):
    _terms()
    invoice = _invoice(terms='N30', **header)
    return invoice, _line(invoice, item, qty)


def _memo_of(invoice, quantity=None):
    """Workflow, Credit Memo on the invoice: each line at the negative of what is left to credit. With ``quantity``,
    the person then types that on each line (a part credit, or more than was sold)."""
    from apps.transactions.models import Invoice
    memo = Invoice.objects.get(pk=_run('credit_memo', 'invoice', invoice.pk)['invoice_id'])
    if quantity is not None:
        save_record(Actor.system(), {'id': memo.pk, 'lines': [
            {'id': line.pk, '_dirty': True, 'quantity': {'active': quantity}} for line in memo.lines.all()]}, model_key='invoice')
    memo.refresh_from_db()
    return memo


def _returns(memo) -> list:
    """The layers the memo's line brought goods back in (not what its copy sold and gave back before it was a memo)."""
    return [e for c in _consumed(memo.lines.get()) for e in c['layers'] if e.get('return')]


def _entered(invoice, sold, item, quantity):
    """A memo whose line is entered at ``quantity`` naming the invoice line it credits, as the command names it."""
    memo = _invoice(terms='N30')
    _line(memo, item, quantity, refs={'credits': {'invoice_id': invoice.pk, 'invoice_line_id': sold.pk}})
    return memo


def _j1_stock():
    """AF-3009 as the walk found it: 10 on the shelf at 4.77."""
    return _stocked(layers=((10, '4.77'),))[0]


def _the_average_moves(item):
    """9 more at 5.1075: with the 6 left at 4.77 the average is 4.9725, the walk's figure (4 x 4.9725 = 19.89)."""
    from apps.products.models import Warehouse
    from apps.products.services.inventory.inventory_layers import create_layer
    from apps.core.models.pending import Pending
    create_layer(item.pk, Warehouse.objects.order_by('pk').first().pk, Decimal('9'), Decimal('5.1075'), reason='test stock')
    Pending.objects.create(model_name='item', record_id=str(item.pk), purpose='inventory-opening', changes={'on_hand': 9.0})
    item.refresh_from_db()
    assert round(item.cost['avg'], 4) == 4.9725


# ── J1, by its figures ──

def test_j1_a_memo_made_from_the_order_brings_the_goods_back_at_what_the_invoice_took_out():
    """An order for 10, 4 invoiced and journalized: inventory -19.08. The average moves to 4.9725. To Invoice on the
    order again, the quantity -4, journalized: inventory +19.08 (it was +19.89, and 0.81 was left)."""
    from apps.orgs.models import OrgBase
    from apps.transactions.models import Invoice, Order, OrderLine
    _terms()
    item = _j1_stock()
    buyer = OrgBase.objects.create(company='J1 Buyer', org_type='customer', is_active=True)
    order = Order.objects.create(customer_id=buyer.pk, terms='N30', status='released', finance={'sales_tax_rate': 0})
    order_line = OrderLine.objects.create(order=order, item={'item_id': item.pk, 'id_num': item.pk, 'description': item.name},
                                          quantity={'active': 10, 'staged': 10}, price={'unit': 6.76, 'precision': 2})
    invoice = Invoice.objects.get(pk=_run('to_invoice', 'order', order.pk, {'lines': [{'line_id': order_line.pk, 'qty': 4}]})['invoice_id'])
    _journalize(invoice)
    assert (_gl(INVENTORY, invoice), _gl(COGS, invoice)) == (-19.08, 19.08)
    _the_average_moves(item)

    memo = Invoice.objects.get(pk=_run('to_invoice', 'order', order.pk, {'lines': [{'line_id': order_line.pk, 'qty': 1}]})['invoice_id'])
    line = memo.lines.get()
    assert line.parent_line_id == order_line.pk                 # the walk's check: tied to the order line
    save_record(Actor.system(), {'id': memo.pk, 'lines': [{'id': line.pk, '_dirty': True, 'quantity': {'active': -4}}]}, model_key='invoice')
    memo.refresh_from_db()
    _journalize(memo)

    assert (_gl(INVENTORY, memo), _gl(COGS, memo)) == (19.08, -19.08)
    assert (_gl(INVENTORY, invoice, memo), _gl(COGS, invoice, memo)) == (0.0, 0.0)
    assert (_gl(INVENTORY), _gl(COGS)) == (0.0, 0.0)            # where they started
    assert _books_agree() == 0.0 and _on_hand(item) == 19
    assert _layer_value(item) == round(10 * 4.77 + 9 * 5.1075, 2)
    order_line.refresh_from_db()
    assert order_line.quantity['remaining'] == 10
    from apps.core.services.balance_checker import check_balances
    checked = check_balances()
    assert checked['balanced'], [f['message'] for f in checked['findings']]


def test_j1_credited_from_the_order_then_credit_memo_is_refused_and_the_books_balance():
    """Browser walk 2026-12-31, defect 33 (N19): the invoice credited in full from its order was credited again in
    full by Workflow, Credit Memo, and the order then had 14 left of 10 ordered. With part credited from the order
    the command credits the rest; journalized, stock and the GL are where they started and the books balance."""
    from apps.core.services.balance_checker import check_balances
    from apps.core.services.door import Refused
    from apps.orgs.models import OrgBase
    from apps.transactions.models import Invoice, Order, OrderLine
    _terms()
    item = _j1_stock()
    buyer = OrgBase.objects.create(company='N19 Buyer', org_type='customer', is_active=True)
    order = Order.objects.create(customer_id=buyer.pk, terms='N30', status='released', finance={'sales_tax_rate': 0})
    order_line = OrderLine.objects.create(order=order, item={'item_id': item.pk, 'id_num': item.pk, 'description': item.name},
                                          quantity={'active': 10, 'staged': 10}, price={'unit': 6.76, 'precision': 2})
    invoice = Invoice.objects.get(pk=_run('to_invoice', 'order', order.pk, {'lines': [{'line_id': order_line.pk, 'qty': 4}]})['invoice_id'])
    _journalize(invoice)
    _the_average_moves(item)

    def from_the_order(quantity):
        memo = Invoice.objects.get(pk=_run('to_invoice', 'order', order.pk, {'lines': [{'line_id': order_line.pk, 'qty': 1}]})['invoice_id'])
        save_record(Actor.system(), {'id': memo.pk, 'lines': [{'id': memo.lines.get().pk, '_dirty': True, 'quantity': {'active': quantity}}]},
                    model_key='invoice')
        memo.refresh_from_db()
        _journalize(memo)
        return memo

    def remaining():
        order_line.refresh_from_db()
        return order_line.quantity['remaining']

    first = from_the_order(-1)                                    # part credited from the order
    assert remaining() == 7
    rest = Invoice.objects.get(pk=_run('credit_memo', 'invoice', invoice.pk, {})['invoice_id'])
    assert rest.lines.get().quantity['active'] == -3              # only what is left
    _journalize(rest)
    assert remaining() == 10
    assert (_gl(INVENTORY, invoice, first, rest), _gl(COGS, invoice, first, rest)) == (0.0, 0.0)
    assert (_gl(INVENTORY), _gl(COGS)) == (0.0, 0.0) and _on_hand(item) == 19

    made = Invoice.objects.count()
    with pytest.raises(Refused) as refused:                       # credited in full: nothing more is made
        _run('credit_memo', 'invoice', invoice.pk, {})
    assert refused.value.code == 'nothing_to_credit' and Invoice.objects.count() == made
    assert remaining() == 10
    checked = check_balances()
    assert checked['balanced'], [f['message'] for f in checked['findings']]


def test_j1_a_memo_made_by_the_command_on_the_invoice_does_the_same():
    item = _j1_stock()
    invoice, sold = _sold(item, 4)
    _journalize(invoice)
    _the_average_moves(item)
    memo = _memo_of(invoice)
    line = memo.lines.get()
    assert line.refs['credits'] == {'invoice_id': invoice.pk, 'invoice_line_id': sold.pk}
    _journalize(memo)
    assert (_gl(INVENTORY, invoice), _gl(INVENTORY, memo)) == (-19.08, 19.08)
    assert (_gl(INVENTORY), _gl(COGS)) == (0.0, 0.0) and _books_agree() == 0.0
    [back] = _returns(memo)
    assert back['unit_cost'] == 4.77 and back['qty'] == -4 and back['credit']['line_id'] == sold.pk


def test_a_bare_memo_names_no_invoice_line_and_comes_back_at_the_average():
    item = _j1_stock()
    invoice, _sold_line = _sold(item, 4)
    _journalize(invoice)
    _the_average_moves(item)
    memo, _returned = _sold(item, -4)
    _journalize(memo)
    assert _gl(INVENTORY, memo) == 19.89 and _gl(INVENTORY) == 0.81     # as before: nothing says which sale it credits
    assert _books_agree() == 0.81


# ── several layers, part credits ──

def test_a_part_credit_takes_each_layers_part_in_proportion_and_the_last_takes_the_rest():
    """4 sold from two layers, 1 at 5.00 and 3 at 6.00: 23.00, 5.75 each. A memo for 2 brings back half of each
    (0.5 at 5.00, 1.5 at 6.00: 11.50), and a second memo for 2 the rest."""
    item = _stocked(layers=((1, '5.00'), (3, '6.00'), (10, '9.00')))[0]
    invoice, sold = _sold(item, 4)
    _journalize(invoice)
    assert _gl(COGS, invoice) == 23.0
    first = _entered(invoice, sold, item, -2)
    assert sorted((e['unit_cost'], e['qty']) for e in _returns(first)) == [(5.0, -0.5), (6.0, -1.5)]
    _journalize(first)
    assert _gl(COGS, first) == -11.5
    second = _memo_of(invoice)              # the command credits what is left: the other 2
    assert second.lines.get().quantity['active'] == -2
    _journalize(second)
    assert _gl(COGS, second) == -11.5
    assert (_gl(INVENTORY, invoice, first, second), _gl(COGS)) == (0.0, 0.0) and _books_agree() == 0.0
    assert _on_hand(item) == 14 and _layer_value(item) == 113.0


def test_a_memo_made_for_all_and_typed_down_then_a_second_for_the_rest_bring_back_what_went_out():
    """The command's memo is for all 4; the person types 2. What it keeps back is the memo's own layers, last in first
    out, not half of each (as test_a_memo_made_smaller...): the second memo brings back the rest, and the two together
    what the invoice took."""
    item = _stocked(layers=((1, '5.00'), (3, '6.00'), (10, '9.00')))[0]
    invoice, _sold_line = _sold(item, 4)
    _journalize(invoice)
    first = _memo_of(invoice, -2)
    _journalize(first)
    second = _memo_of(invoice)
    assert second.lines.get().quantity['active'] == -2
    _journalize(second)
    assert round(_gl(COGS, first) + _gl(COGS, second), 2) == -23.0
    assert (_gl(INVENTORY, invoice, first, second), _gl(COGS)) == (0.0, 0.0) and _books_agree() == 0.0
    assert _on_hand(item) == 14 and _layer_value(item) == 113.0


def test_what_was_never_sold_comes_back_at_the_average():
    """4 sold at 4.77; a memo for 6: 4 at 4.77 and the 2 nobody bought at the average."""
    item = _j1_stock()
    invoice, _sold_line = _sold(item, 4)
    _journalize(invoice)
    item.refresh_from_db()
    memo = _memo_of(invoice, -6)
    parts = sorted((e['qty'], e['unit_cost'], bool(e.get('credit'))) for e in _returns(memo))
    assert parts == [(-4.0, 4.77, True), (-2.0, 4.77, False)]
    assert _on_hand(item) == 12


def test_a_second_memo_does_not_bring_the_same_goods_back_at_the_invoices_cost_twice():
    item = _j1_stock()
    invoice, _sold_line = _sold(item, 4)
    _journalize(invoice)
    _the_average_moves(item)
    invoice, sold = invoice, _sold_line
    [first] = _returns(_memo_of(invoice))
    assert first['credit'] and first['unit_cost'] == 4.77
    # The command makes no second memo of an invoice credited in full (test_the_credit_memo_of_an_invoice.py). One
    # entered naming the same line brings its goods back at the average: nothing of that line is still out.
    [back] = _returns(_entered(invoice, sold, item, -4))
    assert not back.get('credit') and back['unit_cost'] != 4.77


def test_a_memo_made_smaller_takes_its_own_return_back_and_the_credit_with_it():
    """-4 made -1: three of the four come off the memo's own layer, and are again out on the invoice line."""
    from apps.products.services.inventory.inventory_layers import taken_out
    item = _j1_stock()
    invoice, sold = _sold(item, 4)
    memo = _memo_of(invoice)
    assert taken_out([sold.pk]) == []
    _set(memo.lines.get(), -1)
    assert [(p['qty'], p['unit_cost']) for p in taken_out([sold.pk])] == [(Decimal('3'), Decimal('4.77'))]
    assert _on_hand(item) == 7
    _journalize(invoice)
    _journalize(memo)
    assert (_gl(INVENTORY, invoice), _gl(INVENTORY, memo)) == (-19.08, 4.77) and _books_agree() == -14.31


# ── sold short ──

def test_sold_short_and_still_short_the_memo_brings_back_what_the_invoice_posted():
    """5 sold with none on the shelf, short at 10.00: the invoice posts 50. The memo brings 5 back at 10.00."""
    item = _item('10.00')
    invoice, sold = _sold(item, 5)
    _journalize(invoice)
    assert _gl(COGS, invoice) == 50.0
    item.cost = {**item.cost, 'avg': 14.0}                       # the average has moved since
    item.save()
    memo = _memo_of(invoice)        # made negative from the start, so it opens no shortage of its own
    assert [(e['qty'], e['unit_cost']) for e in _returns(memo)] == [(-5.0, 10.0)]
    _journalize(memo)
    assert (_gl(COGS, invoice, memo), _gl(INVENTORY, invoice, memo)) == (0.0, 0.0)
    _books_agree()


def test_sold_short_and_filled_after_it_posted_the_memo_brings_back_what_was_left_to_the_invoice():
    """Filled by 5 at 12.00 while the invoice stood posted: the invoice keeps its 50 (inventory_layers.short_parts,
    journalize._taken_short) and the receipt posts the 10 difference. The memo brings back the invoice's 50."""
    item = _item('10.00')
    invoice, sold = _sold(item, 5)
    _journalize(invoice)
    _run('journalize', 'receipt', _receive(item, 5, 12.0).pk)
    assert (_gl(COGS), _gl(INVENTORY)) == (60.0, 0.0)
    memo = _memo_of(invoice)
    _journalize(memo)
    assert (_gl(COGS, invoice, memo), _gl(INVENTORY, invoice, memo)) == (0.0, 0.0)
    assert (_gl(COGS), _gl(INVENTORY)) == (10.0, 50.0)          # the receipt's difference is the receipt's
    assert _books_agree() == 50.0 and _layer_value(item) == 50.0


def test_sold_short_and_filled_before_it_posted_the_memo_brings_back_what_the_receipt_posted_for_it():
    """Filled while the invoice was not journalized: the receipt posts the whole cost of those goods, 60, and the
    invoice none. They come back at the cost of the layer that filled them, so the books are where they started."""
    item = _item('10.00')
    invoice, sold = _sold(item, 5)
    _run('journalize', 'receipt', _receive(item, 5, 12.0).pk)
    _journalize(invoice)
    assert (_gl(COGS), _gl(INVENTORY), _gl(COGS, invoice)) == (60.0, 0.0, 0.0)
    memo = _memo_of(invoice)
    _journalize(memo)
    assert (_gl(COGS), _gl(INVENTORY)) == (0.0, 60.0)
    assert _books_agree() == 60.0 and _layer_value(item) == 60.0


def test_the_shortage_a_document_posts_is_the_sum_of_its_parts():
    """One working out of what a line took short: the journal's figure (_taken_short) is short_parts' own."""
    from apps.accounts.services.journalize import _taken_short
    from apps.products.services.inventory.inventory_layers import left_to_the_document, short_parts
    item = _item('10.00')
    invoice, sold = _sold(item, 5)
    _journalize(invoice)
    _receive(item, 2, 12.0)
    parts = short_parts('invoiceline', [sold.pk])
    assert [(p['qty'], p['unit_cost'], p['filled'], p['documents']) for p in parts] == [
        (Decimal('3'), Decimal('10.0'), False, True), (Decimal('2.0'), Decimal('10.0'), True, True)]
    [(deficit, cost)] = _taken_short('invoiceline', [sold.pk])
    assert cost == Decimal('50') and left_to_the_document([deficit.pk]) == {deficit.pk: Decimal('20')}


# ── the memo names its lines whoever makes it ──

def test_a_memo_made_by_sales_names_the_invoice_line_too(shipped_access):
    """The server's own note, so a role whose list would not write it still gets it."""
    from apps.transactions.models import Invoice
    from tests.command_roles import login
    item = _j1_stock()
    invoice, sold = _sold(item, 4)
    Invoice.objects.filter(pk=invoice.pk).update(security_level=1)
    type(sold).objects.filter(pk=sold.pk).update(security_level=1)
    person, _client = login('sales')
    out = run_command(Actor(user=person), 'credit_memo', 'invoice', invoice.pk, {})
    assert Invoice.objects.get(pk=out['invoice_id']).lines.get().refs['credits']['invoice_line_id'] == sold.pk


from tests.command_roles import shipped_access  # noqa: E402,F401  (a fixture)
