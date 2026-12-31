"""products 0036 (Bill, Q906): at upgrade, each item takes the last cost of its newest receipt that stands, once, as
a receipt saved today offers it; the layer keeps the figure written over, so ending that receipt later gives it back.
Run here on a database that has received, sold and posted as the old code left it (no receipt had written cost.last,
no layer kept anything), with the models as they were (tests/test_migrations_on_a_used_database.py), and twice.

It changes no journal row, no layer's quantity and no average: the Balance Check is BALANCED before and after, on the
same figures.
"""
from decimal import Decimal

import pytest

from apps.accounts.models import GlJournal
from apps.core.services.balance_checker import check_balances
from apps.products.models import InventoryLayer, Item
from apps.products.services.price_resolver import resolve_cost
from tests.test_a_receipt_moves_the_items_last_cost import _cost, _end, _kept, _sell, _typed_before
from tests.test_deficit_fill import _receive, _run
from tests.test_migrations_on_a_used_database import _migrate

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]
NAME = '0036_an_item_received_before_takes_its_last_cost'


def _as_the_old_code_left_it(item, last=3.57):
    """No receipt wrote the last cost, and no layer kept what it wrote over."""
    for layer in InventoryLayer.objects.filter(item_id=item.pk):
        InventoryLayer.objects.filter(pk=layer.pk).update(cost={k: v for k, v in layer.cost.items() if k != 'last_before'})
    Item.objects.filter(pk=item.pk).update(cost={**_cost(item), 'last': last})


def _figures():
    """What must not move: every journal row, every layer's quantity and unit cost, every item's average and standard."""
    return (sorted((r.account, str(r.debit or 0), str(r.credit or 0), r.source_model, r.source_id) for r in GlJournal.objects.all()),
            sorted((layer.pk, str(layer.quantity), str(layer.unit_cost())) for layer in InventoryLayer.objects.all()),
            sorted((item.pk, str(item.cost.get('avg')), str(item.cost.get('standard')), str(item.quantity)) for item in Item.objects.all()))


def _checked():
    result = check_balances()
    assert result['balanced'], [f['message'] for f in result['findings']]
    return sorted((f['check'], f.get('record_id')) for f in result['findings'])


@pytest.fixture
def used():
    """Five items as a used database holds them."""
    posted = _typed_before()                                # received twice, sold, the first receipt and the sale posted
    first = _receive(posted, 10, 4.0)
    _receive(posted, 10, 6.0)
    assert _run('journalize', 'receipt', first.pk).get('created')
    invoice, _line = _sell(posted, 3)
    from apps.accounts.services.journalize import journalize_invoice
    assert journalize_invoice(invoice.pk).get('created')
    open_one = _typed_before()                              # received once, nothing posted
    receipt = _receive(open_one, 5, 7.25)
    never = _typed_before(last=9.99)                        # never received
    ended = _typed_before()                                 # its only receipt was canceled
    _end(_receive(ended, 5, 8.0))
    older = _typed_before()                                 # its newest receipt was canceled; an older one stands
    _receive(older, 5, 4.5)
    _end(_receive(older, 5, 5.5))
    for item in (posted, open_one, never, ended, older):
        _as_the_old_code_left_it(item, 9.99 if item is never else 3.57)
    Item.objects.filter(pk=posted.pk).update(ida='ZZ-POSTED')
    return {'posted': posted, 'open': open_one, 'never': never, 'ended': ended, 'older': older, 'receipt': receipt}


def test_each_item_takes_its_newest_standing_receipts_price_and_no_figure_of_the_books_moves(used, capsys):
    before, findings = _figures(), _checked()
    _migrate('products', NAME)
    said = capsys.readouterr().out
    assert (_cost(used['posted'])['last'], _cost(used['open'])['last'], _cost(used['older'])['last']) == (6.0, 7.25, 4.5)
    assert _cost(used['never'])['last'] == 9.99 and _cost(used['ended'])['last'] == 3.57        # no receipt stands: left
    assert _kept(used['posted']) == [3.57] and _kept(used['open']) == [3.57] and _kept(used['older']) == [3.57]
    assert _kept(used['never']) == [] and _kept(used['ended']) == []
    assert resolve_cost(used['posted'].pk).unit == Decimal('6')
    assert _figures() == before and _checked() == findings
    assert 'item ZZ-POSTED: last cost 3.57 -> 6 ' in said
    assert said.count(': last cost ') == 3 and '3 items took the last cost of the newest receipt that stands' in said


def test_a_second_run_changes_nothing_and_says_so(used, capsys):
    _migrate('products', NAME)
    after = {name: _cost(item) for name, item in used.items() if name != 'receipt'}
    kept = sorted((layer.pk, str(layer.cost)) for layer in InventoryLayer.objects.all())
    capsys.readouterr()
    _migrate('products', NAME)
    assert {name: _cost(item) for name, item in used.items() if name != 'receipt'} == after
    assert sorted((layer.pk, str(layer.cost)) for layer in InventoryLayer.objects.all()) == kept
    assert '0 items took' in capsys.readouterr().out


def test_ending_the_receipt_afterward_gives_back_what_the_item_had(used):
    _migrate('products', NAME)
    assert _cost(used['open'])['last'] == 7.25
    _end(used['receipt'])
    assert _cost(used['open'])['last'] == 3.57
    _checked()


def test_a_figure_typed_after_the_upgrade_holds(used):
    """Q907 on an upgraded database: the layer has offered, so a sale does not write the receipt's price again."""
    _migrate('products', NAME)
    Item.objects.filter(pk=used['open'].pk).update(cost={**_cost(used['open']), 'last': 8.0})
    _sell(used['open'], 1)
    assert _cost(used['open'])['last'] == 8.0


def test_an_item_whose_last_cost_is_already_the_receipts_is_not_counted_and_its_layer_still_keeps(used, capsys):
    Item.objects.filter(pk=used['open'].pk).update(cost={**_cost(used['open']), 'last': 7.25})
    _migrate('products', NAME)
    assert ': last cost ' in (said := capsys.readouterr().out) and '2 items took' in said
    assert _cost(used['open'])['last'] == 7.25 and _kept(used['open']) == [7.25]


def test_a_database_with_no_receipt_is_passed(capsys):
    never = _typed_before(last=9.99)
    _migrate('products', NAME)
    assert _cost(never)['last'] == 9.99 and '0 items took' in capsys.readouterr().out


def test_a_last_cost_kept_as_text_that_is_already_the_receipts_price_is_not_said_or_counted(capsys):
    """The demo keeps cost.last as text. "8.97" and a receipt at 8.97 are one figure (first run on posted data,
    fixes/suite-m30.md: AF-2590 was printed "8.97 -> 8.97" and counted). The item's row is left as it is; its layer
    still keeps what it would have written over, which is the mark that the receipt has offered (Q907)."""
    item = _typed_before()
    receipt = _receive(item, 5, 8.97)
    _as_the_old_code_left_it(item, '8.97')
    _migrate('products', NAME)
    said = capsys.readouterr().out
    assert ': last cost ' not in said and '0 items took' in said
    assert _cost(item)['last'] == '8.97' and _kept(item) == ['8.97']
    from apps.products.services.inventory.inventory_layers import recalc_average_cost
    recalc_average_cost(item.pk)                            # offered: a recalculation writes nothing
    assert _cost(item)['last'] == '8.97'
    Item.objects.filter(pk=item.pk).update(cost={**_cost(item), 'last': 9.5})
    recalc_average_cost(item.pk)
    assert _cost(item)['last'] == 9.5                       # and a figure typed after holds
    Item.objects.filter(pk=item.pk).update(cost={**_cost(item), 'last': '8.97'})
    _end(receipt)
    assert _cost(item)['last'] == '8.97'                    # given back: what it was before, as it was kept
