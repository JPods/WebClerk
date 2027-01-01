"""Journalize says when an invoice posts without a cost its lines hold (Bill, 2027-01-01, Q931: "warn").

Seven wc_demo invoices, saved before sales wrote stock movements, posted revenue and no cost of goods, and nothing said
so. Every door that posts an invoice now says it, before where a person can answer and in the answer where nobody can.
It never stops a post, and the entry is what it was.
"""
import pytest

from apps.accounts.models import GlJournal
from apps.core.services.door import Actor
from tests.command_roles import login, result, run, shipped_access  # noqa: F401  the fixture
from tests.test_an_invoices_margin_is_from_the_posted_cost import _sold
from tests.test_deficit_fill import COGS, _item, _net, _receive, _run
from tests.test_stock_layers_follow_sales import _stocked

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]
SAID = 'no stock movement or shortage stands behind'


def _ready(invoice, status='released'):
    from apps.accounts.models import Term
    from apps.transactions.models import Invoice
    Term.objects.get_or_create(ida='N30', defaults={'name': 'N30', 'is_active': True})
    Invoice.objects.filter(pk=invoice.pk).update(terms='N30', status=status)
    invoice.refresh_from_db()
    return invoice


def _forget(*lines):
    """As a sale from before 2026-09-26: no movement names its lines."""
    from apps.products.models.inventory_layer import InventoryMovement
    InventoryMovement.objects.filter(parent_model='invoiceline', parent_id__in=[l.pk for l in lines]).delete()


def _old_sale(qty=2, **kw):
    item, _ = _stocked(layers=((10, '9.00'),))
    invoice, lines = _sold(item, qty, **kw)
    _forget(*lines)
    return _ready(invoice), lines[0]


def _preview(invoice, actor=None):
    from apps.transactions.services.journal_preview import preview_for
    return preview_for('invoice', invoice.pk, actor or Actor.system())


def _entry(invoice):
    return sorted(GlJournal.objects.filter(source_model='invoice', source_id=invoice.pk).values_list('account', 'debit', 'credit'), key=str)


# ── what is warned of ─────────────────────────────────────────────────

@pytest.mark.parametrize('qty, missing', [(2, '18.00'), (-1, '-9.00')])
def test_a_sale_or_a_credit_with_no_stock_behind_it_is_warned_of_before_and_after(qty, missing):
    invoice, line = _old_sale(qty)
    said = _preview(invoice)['warning']
    assert said.startswith(f'{invoice.ida or invoice.pk} posts no cost for line {line.line_number}') and SAID in said
    assert f'Missing cost: {missing}.' in said and 'unjournalized' not in said
    out = _run('journalize', 'invoice', invoice.pk)
    assert out['created'] == 2 and out['warning'] == said                            # posted all the same
    assert _net(COGS, ('invoice', invoice.pk)) == 0
    assert 'warning' not in _preview(invoice)                                        # it is posted: nothing to ask


def test_an_item_no_longer_in_the_database_is_warned_of():
    from apps.transactions.models import InvoiceLine
    invoice, line = _old_sale()
    InvoiceLine.objects.filter(pk=line.pk).update(item_fk=None, item={'item_id': 99999999, 'ida_item': 'GONE-1'})
    assert '(GONE-1)' in _preview(invoice)['warning']


def test_only_the_line_without_stock_is_named():
    item, _ = _stocked(layers=((10, '9.00'),))
    invoice, (one, two) = _sold(item, 2, 3)
    _forget(two)
    said = _preview(_ready(invoice))['warning']
    assert f'line {two.line_number} ' in said and f'line {one.line_number} ' not in said and '27.00' in said


def test_journalized_again_the_cost_the_ledger_held_is_warned_of():
    """The 26 older invoices of wc_demo: their entry holds the lines' cost, and a second one would hold none."""
    item, _ = _stocked(layers=((10, '9.00'),))
    invoice, (line,) = _sold(item, 2)
    _ready(invoice)
    assert 'warning' not in _run('journalize', 'invoice', invoice.pk)
    _forget(line)
    _run('unjournalize', 'invoice', invoice.pk, {'reason': 'test'})
    said = _preview(invoice)['warning']
    assert 'Before it was unjournalized, the ledger held 18.00 of its cost.' in said
    assert _run('journalize', 'invoice', invoice.pk)['warning'] == said
    _run('unjournalize', 'invoice', invoice.pk, {'reason': 'again'})                 # what it held last was nothing
    assert 'ledger held' not in _preview(invoice)['warning'] and SAID in _preview(invoice)['warning']


@pytest.mark.parametrize('now', ['untracked', 'cost 0'])
def test_the_cost_the_ledger_held_is_warned_of_though_the_line_would_not_be(now):
    from apps.transactions.models import InvoiceLine
    item, _ = _stocked(layers=((10, '9.00'),))
    invoice, (line,) = _sold(item, 2)
    _ready(invoice)
    _run('journalize', 'invoice', invoice.pk)
    _forget(line)
    _run('unjournalize', 'invoice', invoice.pk, {'reason': 'test'})
    if now == 'untracked':
        item.flags = {**(item.flags or {}), 'not_tracked': True}
        item.save()
    else:
        line.refresh_from_db()
        InvoiceLine.objects.filter(pk=line.pk).update(totals={**line.totals, 'cost': 0})
    said = _preview(invoice)['warning']
    assert 'the ledger held 18.00' in said and ('Missing cost' in said) is (now == 'untracked')


def test_an_unjournalized_invoice_previews_the_entry_it_will_post_not_the_one_taken_back():
    """The preview answered posted, with the reversed entry and its cost, so nothing could be asked before posting."""
    invoice, _line = _old_sale()
    _run('journalize', 'invoice', invoice.pk)
    assert _preview(invoice)['posted'] is True
    _run('unjournalize', 'invoice', invoice.pk, {'reason': 'test'})
    again = _preview(invoice)
    assert again['posted'] is False and len(again['entries']) == 2
    _run('journalize', 'invoice', invoice.pk)
    assert _preview(invoice)['posted'] is True and len(_preview(invoice)['entries']) == 2


# ── where zero is right ───────────────────────────────────────────────

def test_a_sale_with_its_stock_is_not_warned_of_planned_or_released_or_posted_again():
    item, _ = _stocked(layers=((10, '9.00'),))
    invoice, _lines = _sold(item, 2)
    assert 'warning' not in _preview(_ready(invoice, 'planned'))
    assert 'warning' not in _run('journalize', 'invoice', invoice.pk)
    _run('unjournalize', 'invoice', invoice.pk, {'reason': 'test'})
    assert 'warning' not in _preview(invoice)


def test_stock_that_cost_nothing_and_a_service_and_a_line_with_no_item_are_not_warned_of():
    from apps.products.models import Item
    from apps.transactions.models import InvoiceLine
    item, _ = _stocked(layers=((10, '0'),))
    invoice, _lines = _sold(item, 2)
    service = Item.objects.create(name='Repair', flags={'not_tracked': True})
    for what in ({'item_id': service.pk, 'description': 'Repair'}, {'description': 'typed by hand'}):
        InvoiceLine.objects.create(invoice=invoice, item=what, quantity={'active': 1},
                                   price={'unit': 50, 'precision': 2}, cost={'unit': 20, 'precision': 2})
    assert 'warning' not in _preview(_ready(invoice))


@pytest.mark.parametrize('received', [False, True])
def test_a_shortage_is_not_warned_of_open_or_waiting_for_its_receipt(received):
    item = _item('3.00')
    invoice, _lines = _sold(item, 3)
    if received:
        _receive(item, 10, 4.0)
    assert 'warning' not in _preview(_ready(invoice))


# ── the entry, and the doors ──────────────────────────────────────────

def test_the_entry_is_what_it_was(monkeypatch):
    from apps.accounts.services import missing_cost
    invoice, _line = _old_sale()
    _run('journalize', 'invoice', invoice.pk)
    told = _entry(invoice)
    _run('unjournalize', 'invoice', invoice.pk, {'reason': 'test'})
    GlJournal.objects.filter(source_id=invoice.pk).delete()
    monkeypatch.setattr(missing_cost, 'missing_cost', lambda *a: None)
    assert 'warning' not in _run('journalize', 'invoice', invoice.pk)
    assert _entry(invoice) == told and len(told) == 2


def test_the_journalize_page_warns_on_the_row_and_answers_it_and_keeps_no_amount():
    from apps.accounts.models import JournalBatch
    from apps.accounts.services.journalize_report import executor, post_selected
    invoice, _line = _old_sale()
    actor = Actor.system()
    rows = [r for r in executor('invoice')({}, actor)['rows'] if r['id'] == invoice.pk]
    assert not rows[0]['waiting'] and 'Missing cost: 18.00.' in rows[0]['warning']    # ready, and warned of
    out = post_selected(actor, 'invoice', [invoice.pk])
    assert not out['refused'] and out['posted'][0]['warning'] == rows[0]['warning']
    kept = JournalBatch.objects.get(ida=out['batch']).config['posted'][0]
    assert kept['warning'] is True and '18.00' not in str(kept)
    invoice.refresh_from_db()
    note = [c for c in invoice.comments['process'] if c.get('source') == 'journalize'][-1]
    assert SAID in str(note) and '18.00' not in str(note)


def test_over_the_api_it_posts_and_says_so_and_without_the_amount_to_who_may_not_see_cost(shipped_access):
    from apps.core.models import Setting
    from apps.core.services import access
    invoice, _line = _old_sale()
    from apps.transactions.models import Invoice
    Invoice.objects.filter(pk=invoice.pk).update(security_level=1)
    _person, client = login('accounting')
    assert 'Missing cost: 18.00.' in result(run(client, 'invoice', invoice.pk, 'journal_preview'))['warning']
    setting = Setting.objects.get(purpose='wc:model', parent_model='invoice')
    acc = setting.config['access']
    acc['sets']['our_view'] = [p for p in acc['sets']['all'] if access.figure_kind(p) not in ('cost', 'margin')]
    for mode in ('view', 'edit'):
        acc['roles']['accounting'][mode] = ['@our_view']
    setting.save()
    access.clear_cache()
    for verb in ('journal_preview', 'journalize'):
        said = result(run(client, 'invoice', invoice.pk, verb))['warning']
        assert SAID in said and 'Missing cost' not in said and '18' not in said.replace(str(invoice.ida or invoice.pk), '')
    row = client.post('/wcapi/manage/', {'action': 'execute_report', 'params': {'report_key': 'journalize_invoice'}},
                      content_type='application/json')
    assert 'Missing cost' not in row.content.decode()


def test_valuing_found_stock_passes_on_what_posting_again_warned_of():
    from apps.products.services.inventory.found_stock_cost import _post_again
    invoice, _line = _old_sale()
    _run('journalize', 'invoice', invoice.pk)
    warnings = []
    assert _post_again(Actor.system(), 'invoice', invoice, 'test', warnings) == ''
    assert len(warnings) == 1 and SAID in warnings[0]
