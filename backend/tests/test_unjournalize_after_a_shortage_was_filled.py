"""Unjournalize stays allowed; the books balance afterwards (Bill, 2026-12-29: "the software will still behave as
it is programmed. We will not over police such behavior but will require actions balance").

A document that shipped or used stock that was not there posts those units at the shortage's cost. A receipt that
fills the shortage afterwards posts only the difference to its own cost, and leaves the rest to that document. So
when the document is unjournalized and journalized again, it posts that rest again: before this, it posted nothing
for the filled units, the cost of goods was lost for good and GL inventory stood above the layers
(working/audit/critic/scrub-hangers-journal-bundle.md, H1).

By hand, the invoice: 5 sold with none on the shelf, short at 10.00. Journalized: COGS 50, inventory -50.
5 received at 12.00 fill it. Receipt journalized: inventory +60, and the fill COGS 10, inventory -10. COGS 60,
inventory 0, shelf 0. Unjournalize the invoice: COGS 10, inventory 50, and the 50 is what the invoice owes.
Journalize it again: COGS 60, inventory 0.
"""
from decimal import Decimal

import pytest

from tests.test_deficit_fill import _deficit, _item, _layer_value, _receive, _run
from tests.test_stock_layers_follow_sales import _invoice, _line

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]

COGS, INVENTORY, WIP, VARIANCE = '5000-cost_of_goods_sold', '1200-inventory', '1210-work_in_process', '5310-inventory_cost_variance'
WHY = {'reason': 'posted in the wrong period'}


def _gl(account):
    from apps.accounts.models import GlJournal
    return round(sum(float((r.debit or 0) - (r.credit or 0)) for r in GlJournal.objects.filter(account=account)), 2)


def _inventory_agrees():
    """The balance check's own answer: (GL inventory, what the stock says it should be), with no finding."""
    from apps.core.services.balance_checker import check_gl_inventory
    findings, checked = check_gl_inventory()
    assert not findings, [f['message'] for f in findings]
    return checked['gl_inventory']


def _sold_short(qty=5):
    from apps.accounts.models import Term
    item = _item('10.00')
    Term.objects.get_or_create(ida='N30', defaults={'name': 'N30', 'is_active': True})
    invoice = _invoice(terms='N30')
    _line(invoice, item, qty)
    return item, invoice


def test_an_invoice_filled_then_unjournalized_posts_its_cost_again():
    item, invoice = _sold_short()
    _run('journalize', 'invoice', invoice.pk)
    receipt = _receive(item, 5, 12.0)
    _run('journalize', 'receipt', receipt.pk)
    assert (_gl(COGS), _gl(INVENTORY), _layer_value(item)) == (60.0, 0.0, 0.0)
    assert _inventory_agrees() == 0.0

    _run('unjournalize', 'invoice', invoice.pk, WHY)
    assert (_gl(COGS), _gl(INVENTORY)) == (10.0, 50.0)
    assert _inventory_agrees() == 50.0                    # what the invoice owes, and the check knows it

    _run('journalize', 'invoice', invoice.pk)
    assert (_gl(COGS), _gl(INVENTORY), _layer_value(item)) == (60.0, 0.0, 0.0)
    assert _inventory_agrees() == 0.0


def test_the_receipt_journalized_after_the_invoice_was_unjournalized():
    """The fill was made while the invoice stood posted, so the receipt posts the difference whenever it posts."""
    item, invoice = _sold_short()
    _run('journalize', 'invoice', invoice.pk)
    receipt = _receive(item, 5, 12.0)
    assert _inventory_agrees() == -50.0                   # filled on the shelf, the receipt's journal still to come
    _run('unjournalize', 'invoice', invoice.pk, WHY)
    assert (_gl(COGS), _gl(INVENTORY)) == (0.0, 0.0) and _inventory_agrees() == 0.0
    _run('journalize', 'receipt', receipt.pk)
    assert (_gl(COGS), _gl(INVENTORY)) == (10.0, 50.0) and _inventory_agrees() == 50.0
    _run('journalize', 'invoice', invoice.pk)
    assert (_gl(COGS), _gl(INVENTORY), _layer_value(item)) == (60.0, 0.0, 0.0)
    assert _inventory_agrees() == 0.0


def test_a_shortage_filled_in_part_posts_both_parts_again():
    """5 short at 10.00, 2 received at 12.00: the invoice owes 2 filled and 3 still open, 50 in all."""
    item, invoice = _sold_short()
    _run('journalize', 'invoice', invoice.pk)
    receipt = _receive(item, 2, 12.0)
    _run('journalize', 'receipt', receipt.pk)
    assert _deficit(item).incremental_remaining('deficit_qty') == Decimal('3')
    assert (_gl(COGS), _gl(INVENTORY)) == (54.0, -30.0) and _inventory_agrees() == -30.0
    _run('unjournalize', 'invoice', invoice.pk, WHY)
    assert (_gl(COGS), _gl(INVENTORY)) == (4.0, 20.0) and _inventory_agrees() == 20.0
    _run('journalize', 'invoice', invoice.pk)
    assert (_gl(COGS), _gl(INVENTORY)) == (54.0, -30.0) and _inventory_agrees() == -30.0


def test_twice_over_it_still_posts_once():
    item, invoice = _sold_short()
    _run('journalize', 'invoice', invoice.pk)
    _run('journalize', 'receipt', _receive(item, 5, 12.0).pk)
    for _ in range(2):
        _run('unjournalize', 'invoice', invoice.pk, WHY)
        _run('journalize', 'invoice', invoice.pk)
    assert (_gl(COGS), _gl(INVENTORY)) == (60.0, 0.0) and _inventory_agrees() == 0.0


def test_a_fill_made_before_the_invoice_posted_is_the_receipts_alone():
    """Filled while the invoice was not journalized: the receipt posts the whole cost, and the invoice none, each time."""
    item, invoice = _sold_short()
    _run('journalize', 'receipt', _receive(item, 5, 12.0).pk)
    assert (_gl(COGS), _gl(INVENTORY)) == (60.0, 0.0)
    _run('journalize', 'invoice', invoice.pk)
    _run('unjournalize', 'invoice', invoice.pk, WHY)
    _run('journalize', 'invoice', invoice.pk)
    assert (_gl(COGS), _gl(INVENTORY)) == (60.0, 0.0) and _inventory_agrees() == 0.0


# ── a workorder ──

def _built_short():
    """10 carts, each 1 frame; no frame on the shelf, so the build uses 10 it does not have."""
    from apps.products.models import Warehouse
    from tests.test_workorder_build import _bom, _item as _part, _run as _do, _wo
    Warehouse.objects.get_or_create(code='MAIN', defaults={'name': 'Main', 'is_active': True})
    cart, frame = _part('Cart'), _part('Frame', cost='5')
    frame.cost = {**frame.cost, 'avg': 5.0}
    frame.save()
    _bom(cart, frame, '1')
    wo, line = _wo(cart, 10)
    _do('expand', wo, line_id=line.pk, depth=1)
    _do('complete', wo)
    return frame, wo


def test_a_workorder_filled_then_unjournalized_posts_its_cost_again():
    """10 frames used short at 5.00 made 10 carts worth 50. Journalized: the carts in at 50, the frames out at 50.
    10 frames received at 5.00 fill the shortage: inventory 50, which is the carts."""
    frame, wo = _built_short()
    assert float(_deficit(frame).changes['unit_cost']) == 5.0
    _run('journalize', 'workorder', wo.pk)
    assert (_gl(WIP), _gl(INVENTORY)) == (0.0, 0.0) and _inventory_agrees() == 0.0
    _run('journalize', 'receipt', _receive(frame, 10, 5.0).pk)
    assert (_gl(WIP), _gl(INVENTORY)) == (0.0, 50.0) and _inventory_agrees() == 50.0

    _run('unjournalize', 'workorder', wo.pk, WHY)
    assert (_gl(WIP), _gl(INVENTORY)) == (0.0, 50.0) and _inventory_agrees() == 50.0   # the frames, owed by the workorder
    _run('journalize', 'workorder', wo.pk)
    assert (_gl(WIP), _gl(INVENTORY)) == (0.0, 50.0) and _inventory_agrees() == 50.0   # the carts: WIP was -50 before the fix


def test_a_workorder_filled_at_another_cost_posts_what_it_posted_before():
    """Received at 7.00: the workorder is complete, so the difference, 20, is its cost variance and WIP holds nothing.
    Unjournalized and journalized again the workorder posts its 50 again, and the check is clean at each step."""
    frame, wo = _built_short()
    _run('journalize', 'workorder', wo.pk)
    _run('journalize', 'receipt', _receive(frame, 10, 7.0).pk)
    filled = (_gl(WIP), _gl(INVENTORY), _gl(VARIANCE))
    assert filled == (0.0, 50.0, 20.0) and _inventory_agrees() == 50.0
    _run('unjournalize', 'workorder', wo.pk, WHY)
    assert _inventory_agrees() == 50.0
    _run('journalize', 'workorder', wo.pk)
    assert (_gl(WIP), _gl(INVENTORY), _gl(VARIANCE)) == filled and _inventory_agrees() == 50.0
