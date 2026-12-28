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
