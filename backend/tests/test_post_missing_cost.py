"""post_missing_cost puts a missing cost into the invoice's own entry, once (Bill, 2027-01-01, Q934: "yes").

Seven wc_demo invoices posted revenue and no cost of goods. The cost goes into each one's own entry, on its date,
against opening equity: inventory and its layers already agree.
"""
from datetime import timedelta

import pytest
from django.core.management import CommandError, call_command

from apps.accounts.management.commands.post_missing_cost import EVENT
from apps.accounts.models import GlJournal
from apps.accounts.services.posted_cost import posted_cost
from tests.test_an_invoices_margin_is_from_the_posted_cost import _sold
from tests.test_deficit_fill import COGS, INVENTORY, _net, _run
from tests.test_journalize_warns_of_a_missing_cost import _forget, _ready
from tests.test_stock_layers_follow_sales import _stocked

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]
EQUITY = '3050-opening_balance_equity'
DAY = 86_400_000


def _posted_without(*quantities, days_ago=40):
    """Invoices as the seven are: journalized, no stock movement behind their lines, dated some weeks back."""
    from apps.transactions.models import Invoice
    item, _ = _stocked(layers=((50, '9.00'),))
    out = []
    for qty in quantities:
        invoice, lines = _sold(item, qty)
        _forget(*lines)
        Invoice.objects.filter(pk=invoice.pk).update(dt_created=invoice.dt_created - days_ago * DAY)
        _ready(invoice)
        assert _run('journalize', 'invoice', invoice.pk)['created']
        invoice.refresh_from_db()
        assert posted_cost(invoice)['cost'] is None and invoice.ida
        out.append(invoice)
    return out


def _item_of(invoice):
    from apps.products.models import Item
    from apps.transactions.models.base_line_model import line_item_id
    return Item.objects.get(pk=line_item_id(invoice.lines.get()))


def _rows(invoice):
    return list(GlJournal.objects.filter(source_id=invoice.pk, event_id=EVENT).order_by('pk'))


def _named(*invoices):
    return ('--invoices', ','.join(i.ida for i in invoices))


def _apply(backup_file, *invoices):
    call_command('post_missing_cost', *_named(*invoices), '--apply', '--backup', backup_file)


def _stock():
    from django.db.models import Sum
    from apps.products.models.inventory_layer import InventoryLayer, InventoryMovement
    gl = GlJournal.objects.filter(account=INVENTORY).aggregate(d=Sum('debit'), c=Sum('credit'))
    return gl, list(InventoryLayer.objects.order_by('pk').values_list('pk', 'quantity', 'cost')), InventoryMovement.objects.count()


def test_a_bare_run_says_what_it_would_add_and_writes_nothing(capsys):
    sale, credit = _posted_without(3, -1)
    before = GlJournal.objects.count()
    call_command('post_missing_cost', *_named(sale, credit))
    said = capsys.readouterr().out
    assert f'debit {COGS}  credit {EQUITY}  27.00' in said and f'debit {EQUITY}  credit {COGS}  9.00' in said
    assert '2 invoice(s), 18.00 net to add' in said and 'Nothing was written.' in said
    assert GlJournal.objects.count() == before


@pytest.mark.parametrize('qty, cost, margin', [(2, 18.0, -4.48), (-1, -9.0, 2.24)])
def test_the_cost_joins_the_invoices_own_entry_and_its_margin_shows(backup_file, qty, cost, margin):
    invoice, = _posted_without(qty)
    line, entry, stock = invoice.lines.get(), GlJournal.objects.filter(source_id=invoice.pk, source_model='invoice').first(), _stock()
    _apply(backup_file, invoice)
    debit, credit = _rows(invoice)
    assert (debit.account, credit.account) == ((COGS, EQUITY) if qty > 0 else (EQUITY, COGS))
    assert debit.debit == credit.credit == abs(cost) and not debit.credit and not credit.debit
    for row in (debit, credit):
        assert (row.ida, row.dt_document, row.source_model, row.type) == (entry.ida, entry.dt_document, 'invoice', 'sales')
        assert 'Repair' in row.note and 'not inventory' in row.note
    assert _net(COGS, ('invoice', invoice.pk)) == cost
    assert _stock() == stock
    invoice.refresh_from_db()
    held = posted_cost(invoice)
    assert (held['cost'], held['margin'], held['complete']) == (cost, margin, True)
    assert held['lines'] == {str(line.pk): {'cost': cost, 'margin': margin}}
    note = str(invoice.comments['process'])
    assert 'Cost of goods added' in note and '18.00' not in note


def test_a_second_run_adds_nothing(backup_file):
    invoice, = _posted_without(2)
    _apply(backup_file, invoice)
    with pytest.raises(CommandError, match='already holds its cost, 18.00'):
        _apply(backup_file, invoice)
    assert len(_rows(invoice)) == 2


def test_an_invoice_whose_cost_is_posted_stops_the_others(backup_file):
    """Also one from before stock movements, whose entry holds its lines' cost: the 26 older ones."""
    bare, = _posted_without(2)
    costed, lines = _sold(_item_of(bare), 1)
    _ready(costed)
    _run('journalize', 'invoice', costed.pk)
    _forget(*lines)
    with pytest.raises(CommandError, match=f'^Nothing was changed. {costed.ida}: the ledger already holds its cost, 9.00'):
        _apply(backup_file, bare, costed)
    assert not _rows(bare) and not _rows(costed)


def test_a_closed_period_stops_them_all(backup_file):
    from apps.accounts.services.period_close import close_period
    from apps.transactions.services.time_sheet import company_day
    old, = _posted_without(2)
    new, lines = _sold(_item_of(old), 1)
    _forget(*lines)
    _ready(new)
    _run('journalize', 'invoice', new.pk)
    close_period((company_day(old.dt_created) + timedelta(days=1)).isoformat(), proceed=True)
    with pytest.raises(CommandError, match=f'{old.ida}: its entry is dated .* in a closed period'):
        _apply(backup_file, new, old)
    assert not _rows(new) and not _rows(old)


def test_an_entry_out_of_balance_takes_back_the_ones_before_it(backup_file):
    good, bad = _posted_without(2, 1)
    row = GlJournal.objects.filter(source_id=bad.pk, source_model='invoice', debit__gt=0).first()
    GlJournal.objects.filter(pk=row.pk).update(debit=row.debit + 1)
    with pytest.raises(CommandError, match=f'{bad.ida}: Out of balance'):
        _apply(backup_file, good, bad)
    assert not _rows(good) and not _rows(bad)
    good.refresh_from_db()
    assert posted_cost(good)['cost'] is None and 'Cost of goods added' not in str(good.comments)


def test_what_cannot_be_repaired_is_refused_and_every_reason_is_given(capsys):
    invoice, = _posted_without(2)
    _run('unjournalize', 'invoice', invoice.pk, {'reason': 'test'})
    with pytest.raises(CommandError, match=f'{invoice.ida}: it is not journalized.*no-such: 0 invoices have'):
        call_command('post_missing_cost', '--invoices', f'{invoice.ida},no-such')
    with pytest.raises(CommandError, match='Name the invoices'):
        call_command('post_missing_cost')


def test_its_rows_alone_can_be_taken_back(backup_file):
    """The way to undo it: the reversal of this one event. The sale's own rows stand, and it can be run again."""
    from apps.accounts.services.ledger_balance import reverse_gl_entries
    invoice, = _posted_without(2)
    _apply(backup_file, invoice)
    invoice.refresh_from_db()
    assert reverse_gl_entries(invoice, 'undo', event_id=EVENT) == 2
    assert posted_cost(invoice)['cost'] is None
    assert _net(COGS, ('invoice', invoice.pk), ('invoice_reversal', invoice.pk)) == 0
    _apply(backup_file, invoice)
    assert posted_cost(invoice)['cost'] == 18.0
