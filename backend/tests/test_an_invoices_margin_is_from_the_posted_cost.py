"""Once an invoice is journalized its margin is worked from the cost in the ledger (Bill, 2027-01-01, Q918: "yes").

Live walk, batch 4: 1073-inv sold 2 AF-3009 for 13.52. Its lines held the item's last cost, 9.00 each, so the panel
said cost 18.00 and margin -4.48, while its cost of goods sold was 9.54. posted_cost is served beside the record;
totals keep what they were. An invoice not journalized, or unjournalized, has none.
"""
import pytest

from apps.accounts.services.posted_cost import posted_cost
from tests.command_roles import login, shipped_access  # noqa: F401  the fixture
from tests.test_deficit_fill import COGS, _item, _net, _receive, _run
from tests.test_stock_layers_follow_sales import _invoice, _stocked

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]


def _journalize(invoice):
    from apps.accounts.services.journalize import journalize_invoice
    out = journalize_invoice(invoice.pk)
    assert out.get('created'), out
    invoice.refresh_from_db()


def _sold(item, *quantities, price=6.76, cost=9.0):
    """An invoice of these quantities, its lines at the item's last cost."""
    from apps.transactions.models import InvoiceLine
    invoice = _invoice(security_level=1)
    lines = [InvoiceLine.objects.create(
        invoice=invoice, item={'item_id': item.pk, 'description': item.name}, quantity={'active': qty, 'staged': qty},
        price={'unit': price, 'precision': 2}, cost={'unit': cost, 'precision': 2}) for qty in quantities]
    invoice.refresh_from_db()
    return invoice, lines


def test_the_walks_invoice_shows_the_posted_cost_and_not_the_last_cost():
    item, _ = _stocked(layers=((10, '4.77'),))
    invoice, (line,) = _sold(item, 2)
    assert invoice.totals['cost'] == 18.0 and posted_cost(invoice) is None           # before: the lines' cost
    _journalize(invoice)
    assert posted_cost(invoice) == {'cost': 9.54, 'margin': 3.98, 'margin_pc': 29.44, 'complete': True,
                                    'lines': {str(line.pk): {'cost': 9.54, 'margin': 3.98}}}
    assert invoice.totals['cost'] == 18.0                                            # nothing stored is changed


def test_unjournalized_it_goes_back_and_journalized_again_it_is_counted_once():
    item, _ = _stocked(layers=((10, '4.77'),))
    invoice, _lines = _sold(item, 2)
    _journalize(invoice)
    _run('unjournalize', 'invoice', invoice.pk, {'reason': 'test'})
    invoice.refresh_from_db()
    assert posted_cost(invoice) is None
    _journalize(invoice)
    assert posted_cost(invoice)['cost'] == 9.54


def test_marked_journalized_with_nothing_in_the_ledger_it_has_no_posted_cost():
    from apps.transactions.models import Invoice
    item, _ = _stocked()
    invoice, _lines = _sold(item, 2)
    Invoice.objects.filter(pk=invoice.pk).update(dt_journaled=1)
    invoice.refresh_from_db()
    assert posted_cost(invoice) is None


def test_two_lines_of_one_item_divide_the_entry_to_the_cent():
    item, _ = _stocked(layers=((1, '0.333'), (1, '0.333'), (8, '0.333')))
    invoice, lines = _sold(item, 1, 1, 1)
    _journalize(invoice)
    out = posted_cost(invoice)
    assert out['cost'] == 1.0 == round(sum(l['cost'] for l in out['lines'].values()), 2)      # 0.33 + 0.33 + 0.34


def test_a_return_line_takes_its_cost_back():
    item, _ = _stocked(layers=((10, '4.00'),))
    invoice, (sale, back) = _sold(item, 3, -1)
    _journalize(invoice)
    out = posted_cost(invoice)
    assert out['cost'] == _net(COGS, ('invoice', invoice.pk)) == 8.0
    assert out['lines'][str(sale.pk)]['cost'] == 12.0 and out['lines'][str(back.pk)]['cost'] == -4.0


def test_a_credit_memos_cost_and_margin_are_negative():
    item, _ = _stocked(layers=((10, '4.77'),))
    memo, _lines = _sold(item, -2)
    _journalize(memo)
    out = posted_cost(memo)
    assert (out['cost'], out['margin'], out['margin_pc']) == (-9.54, -3.98, 0.0)     # the engine gives a credit no percent


@pytest.mark.parametrize('invoice_first, before', [(True, 9.0), (False, None)])
def test_shipped_before_received_the_receipt_posts_the_rest_of_the_cost(invoice_first, before):
    """3 shipped short at 3.00, received at 4.00. Until the receipt is journalized part of the cost is not posted."""
    item = _item('3.00')
    invoice, (line,) = _sold(item, 3)
    if invoice_first:
        _journalize(invoice)
        assert posted_cost(invoice)['complete'] is True
    receipt = _receive(item, 10, 4.0)
    if not invoice_first:
        _journalize(invoice)
    out = posted_cost(invoice)
    assert (out['cost'], out['complete']) == (before, False)
    _run('journalize', 'receipt', receipt.pk)
    out = posted_cost(invoice)
    assert (out['cost'], out['complete']) == (12.0, True)
    assert out['cost'] == _net(COGS, ('invoice', invoice.pk), ('receipt', receipt.pk))
    assert out['lines'][str(line.pk)]['cost'] == 12.0


def test_an_entry_the_stock_does_not_explain_is_given_whole_and_by_no_line():
    from apps.products.models.inventory_layer import InventoryMovement
    item, _ = _stocked(layers=((10, '4.77'),))
    invoice, lines = _sold(item, 2)
    _journalize(invoice)
    InventoryMovement.objects.filter(parent_model='invoiceline', parent_id=lines[0].pk).delete()
    out = posted_cost(invoice)
    assert out['cost'] == 9.54 and out['lines'] is None


NOT_KNOWN = {'cost': None, 'margin': None, 'margin_pc': None, 'complete': True, 'lines': None}


@pytest.mark.parametrize('qty', [2, -1])
def test_a_sale_from_before_movements_were_kept_posts_no_cost_and_its_margin_is_not_known(qty):
    """wc_demo's 1020, 1023, 1035, 1049, 1051, 1052 (a credit) and 1053-inv: saved before 2026-09-26, so no stock
    movement names their lines, and journalized after. Journalizing finds no cost, and posts the revenue."""
    from apps.products.models.inventory_layer import InventoryMovement
    item, _ = _stocked(layers=((10, '4.77'),))
    invoice, (line,) = _sold(item, qty)
    InventoryMovement.objects.filter(parent_model='invoiceline', parent_id=line.pk).delete()
    _journalize(invoice)
    assert _net(COGS, ('invoice', invoice.pk)) == 0
    assert posted_cost(invoice) == NOT_KNOWN


def test_such_a_sale_posted_by_its_lines_cost_then_unjournalized_and_posted_again_is_not_known():
    from apps.accounts.models import GlJournal
    from apps.products.models.inventory_layer import InventoryMovement
    item, _ = _stocked(layers=((10, '9.00'),))
    invoice, (line,) = _sold(item, 2)
    _journalize(invoice)
    InventoryMovement.objects.filter(parent_model='invoiceline', parent_id=line.pk).delete()
    assert posted_cost(invoice)['cost'] == 18.0                                      # its entry stands
    _run('unjournalize', 'invoice', invoice.pk, {'reason': 'test'})
    invoice.refresh_from_db()
    _journalize(invoice)
    assert GlJournal.objects.filter(source_model='invoice_reversal', source_id=invoice.pk, account=COGS).exists()
    assert posted_cost(invoice) == NOT_KNOWN


@pytest.mark.parametrize('cost, expected', [(9.0, None), (0.0, 0.0)])
def test_an_item_that_holds_no_stock_posts_no_cost(cost, expected):
    """A service with a cost on its line: not known. One that costs nothing: zero, and 100% is right."""
    item, _ = _stocked()
    item.flags = {**(item.flags or {}), 'not_tracked': True}
    item.save()
    invoice, _lines = _sold(item, 2, cost=cost)
    assert invoice.totals['cost'] == cost * 2
    _journalize(invoice)
    out = posted_cost(invoice)
    assert out['cost'] == expected and out['margin_pc'] == (None if expected is None else 100.0)


def test_zero_is_kept_where_the_stock_cost_nothing():
    item, _ = _stocked(layers=((10, '0'),))
    invoice, _lines = _sold(item, 2)
    _journalize(invoice)
    out = posted_cost(invoice)
    assert (out['cost'], out['margin_pc'], out['complete']) == (0.0, 100.0, True)


def test_zero_is_kept_where_a_return_cancels_the_cost_of_a_sale():
    item, _ = _stocked(layers=((10, '4.00'),))
    invoice, (sale, _back) = _sold(item, 2, -2)
    sale.price = {**sale.price, 'unit': 8.0}              # sold for more than is given back: there is revenue to post
    sale.save()
    invoice.refresh_from_db()
    _journalize(invoice)
    out = posted_cost(invoice)
    assert out['cost'] == 0.0 and out['margin'] == 2.48


def _served(client, invoice):
    answer = client.get(f'/wcapi/invoice/{invoice.pk}/')
    assert answer.status_code == 200, answer.content
    return answer.json()['data']['record']


def test_it_is_served_to_a_role_that_views_cost_and_to_no_other(shipped_access):
    from apps.core.models import Setting
    from apps.core.services import access
    item, _ = _stocked(layers=((10, '4.77'),))
    invoice, _lines = _sold(item, 2)
    _person, sales = login('sales')
    assert _served(sales, invoice)['posted_cost'] is None                            # not journalized
    _journalize(invoice)
    assert _served(sales, invoice)['posted_cost']['cost'] == 9.54

    # A company that leaves cost and margin out of this role's list.
    setting = Setting.objects.get(purpose='wc:model', parent_model='invoice')
    acc = setting.config['access']
    acc['sets']['our_view'] = [p for p in acc['sets']['all'] if access.figure_kind(p) not in ('cost', 'margin')]
    for mode in ('view', 'edit'):
        acc['roles']['sales'][mode] = ['@our_view']
    setting.save()
    access.clear_cache()
    record = _served(sales, invoice)
    assert record['posted_cost'] is None and 'cost' not in record['totals']


def test_a_customer_is_sent_none_of_it(shipped_access):
    item, _ = _stocked(layers=((10, '4.77'),))
    invoice, _lines = _sold(item, 2)
    _journalize(invoice)
    _person, client = login('customer', customer_id=invoice.customer_id)
    record = (client.get(f'/wcapi/invoice/{invoice.pk}/').json().get('data') or {}).get('record') or {}
    assert record.get('id') == invoice.pk and record['posted_cost'] is None
