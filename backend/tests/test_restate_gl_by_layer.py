"""The GL-by-layer restatement runs once, and takes back only an invoice's own cost entry (L2c-038, L2c-039)."""
from decimal import Decimal

import pytest
from django.core.management import CommandError, call_command
from django.db.models import Sum

from apps.accounts.management.commands.restate_gl_by_layer import Command
from apps.accounts.models import GlAccount, GlJournal
from apps.products.models import Item
from apps.products.models.inventory_layer import InventoryLayer, InventoryMovement
from apps.products.models.warehouse import Warehouse
from apps.transactions.models import Invoice

pytestmark = pytest.mark.django_db


@pytest.fixture
def old_books(chart_of_accounts):
    """An invoice posted before the rule: its cost at the item's, 60; its layer says 55. With it, a pair on
    another account of the cost-of-goods class, which is no part of its cost."""
    roles = chart_of_accounts
    GlAccount.objects.create(ida='5190-other_goods', name='Other goods', type='cost-of-sales', category='cost-of-sales',
                             used_for='cogs')
    item = Item.objects.create(ida='W-1', name='Widget')
    warehouse = Warehouse.objects.create(name='W', code='W')
    layer = InventoryLayer.objects.create(item=item, warehouse=warehouse, parent_model='workorder', parent_id=1,
                                          quantity={'received': 5, 'issued': 1}, cost={'landed': 55})
    invoice = Invoice.objects.create(status='released')
    line = invoice.lines.create(item_fk=item, quantity={'active': 1}, price={'unit': 100}, cost={'unit': 60})
    InventoryMovement.objects.filter(parent_model='invoiceline', parent_id=line.pk).delete()
    InventoryMovement.objects.create(item=item, warehouse=warehouse, inventory_layer=layer, quantity=-1,
                                     movement_type=InventoryMovement.MOVEMENT_ISSUE, parent_model='invoiceline',
                                     parent_id=line.pk)
    Invoice.objects.filter(pk=invoice.pk).update(dt_journaled=1)
    gls = item.gls or {}
    invoice.cost = gls.get('cogs') or roles['cost_of_goods_sold']
    invoice.stock = gls.get('inventory') or roles['inventory']
    _pair(invoice, roles['accounts_receivable'], roles['sales_revenue'], 100)
    _pair(invoice, invoice.cost, invoice.stock, 60)
    _pair(invoice, '5190-other_goods', roles['accounts_payable'], 9)
    return invoice


def _pair(invoice, debit, credit, amount):
    for side, account in (('debit', debit), ('credit', credit)):
        GlJournal.objects.create(ida='SJ-1', account=account, source_model='invoice', source_id=invoice.pk, **{side: amount})


def _net(invoice, account=None):
    rows = GlJournal.objects.filter(source_id=invoice.pk, source_model__startswith='invoice')
    out = (rows.filter(account=account) if account else rows).aggregate(d=Sum('debit'), c=Sum('credit'))
    return Decimal(str(out['d'] or 0)) - Decimal(str(out['c'] or 0))


def test_the_cost_is_restated_and_nothing_else_moves(old_books):
    Command()._refuse_a_second_run()
    Command()._invoices(True)
    assert (_net(old_books, old_books.cost), _net(old_books, old_books.stock)) == (55, -55)
    assert _net(old_books, '5190-other_goods') == 9
    assert _net(old_books) == 0


def test_a_second_run_is_refused_and_writes_nothing(old_books):
    Command()._invoices(True)
    rows = GlJournal.objects.count()
    with pytest.raises(CommandError, match='already posted by layer'):
        call_command('restate_gl_by_layer')
    assert GlJournal.objects.count() == rows


def test_a_reversal_that_does_not_balance_stops_the_run(old_books, chart_of_accounts):
    _pair(old_books, old_books.cost, chart_of_accounts['labor_applied'], 25)
    with pytest.raises(CommandError, match='do not balance'):
        Command()._invoices(True)


# ── the whole restatement, and the books against the stock afterwards ──────────────



def _restate():
    """What the command does with --apply, in its order (the backup it asks for first is not this test's matter)."""
    command = Command()
    command._refuse_a_second_run()
    for part in (command._openings, command._purchases, command._orphan_purchase_rows, command._invoices,
                 command._adjustments, command._missing_movements, command._workorders):
        part(True)


def _account(account):
    out = GlJournal.objects.filter(account=account).aggregate(d=Sum('debit'), c=Sum('credit'))
    return float(Decimal(str(out['d'] or 0)) - Decimal(str(out['c'] or 0)))


def _posted_the_old_way(invoice, item, cost):
    """Journalized before the rule: its cost of goods at the item's cost, typed in one pair."""
    from apps.accounts.services.journalize import _get_item_gls, _role
    Invoice.objects.filter(pk=invoice.pk).update(dt_journaled=1, status='released')
    gls = _get_item_gls(item.pk)
    _pair(invoice, gls.get('cogs') or _role('cost_of_goods_sold'), gls.get('inventory') or _role('inventory'), cost)


def _agrees():
    from apps.core.services.balance_checker import check_gl_inventory
    findings, checked = check_gl_inventory()
    assert not findings, [f['message'] for f in findings]
    return checked['gl_inventory']


def test_an_ordinary_sale_from_opening_stock_ends_with_the_gl_at_what_the_layers_hold(chart_of_accounts):
    """15 on the shelf in layers at 1, 2 and 3 (30), opened by nobody; 7 sold, which took 5 at 1 and 2 at 2 (9),
    posted the old way at 21. Restated: the opening is 30 to equity, the sale costs 9, and 21 is left."""
    from tests.test_stock_layers_follow_sales import _invoice, _line, _stocked
    item, _warehouse = _stocked()
    invoice = _invoice()
    _line(invoice, item, 7)
    _posted_the_old_way(invoice, item, 21)
    _restate()
    assert (_account('5000-cost_of_goods_sold'), _account('1200-inventory'), _account(chart_of_accounts['opening_balance_equity'])) == (9.0, 21.0, -30.0)
    assert _agrees() == 21.0
    assert not GlJournal.objects.filter(event_id='opening-reclass').exists()


def test_a_sale_whose_shortage_a_receipt_filled_is_not_taken_for_one_from_before_layers(chart_of_accounts):
    """5 sold with none on the shelf, short at 10.00, posted the old way at 50; 5 received at 12.00 since, the
    receipt not yet journalized. The sale has no movement of its own and no open shortage, so it used to read as a
    sale from before layers and its 50 went to opening equity; with the receipt journalized, inventory then stood
    at 50 over an empty shelf. It is restated at the shortage's cost, 50, and the receipt posts the other 10."""
    from tests.test_deficit_fill import _item, _receive, _run
    from tests.test_stock_layers_follow_sales import _invoice, _line
    item = _item('10.00')
    invoice = _invoice()
    _line(invoice, item, 5)
    _posted_the_old_way(invoice, item, 50)
    receipt = _receive(item, 5, 12.0)
    _restate()
    assert (_account('5000-cost_of_goods_sold'), _account('1200-inventory'), _account(chart_of_accounts['opening_balance_equity'])) == (50.0, -50.0, 0.0)
    assert not GlJournal.objects.filter(event_id='opening-reclass').exists()
    assert _agrees() == -50.0                              # the receipt's journal is still to come
    _run('journalize', 'receipt', receipt.pk)
    assert (_account('5000-cost_of_goods_sold'), _account('1200-inventory'), _account(chart_of_accounts['opening_balance_equity'])) == (60.0, 0.0, 0.0)
    assert _agrees() == 0.0


def test_a_sale_from_before_layers_still_goes_to_opening_equity(chart_of_accounts):
    """No movement, no shortage: the goods were stock the books opened with. That path is as it was."""
    from tests.test_deficit_fill import _item
    from tests.test_stock_layers_follow_sales import _invoice, _line
    from apps.core.models import Pending
    item = _item('10.00')
    invoice = _invoice()
    line = _line(invoice, item, 5)
    Pending.objects.filter(changes__parent_model='invoiceline', changes__parent_id=line.pk).delete()
    _posted_the_old_way(invoice, item, 50)
    _restate()
    assert (_account('5000-cost_of_goods_sold'), _account('1200-inventory'), _account(chart_of_accounts['opening_balance_equity'])) == (50.0, 0.0, -50.0)
