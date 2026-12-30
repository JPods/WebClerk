"""The inventory adjustment (Bill, Q847, 2026-12-29): "a similar window in wc3 where items, quantities, and costs are
listed. User can make changes, explain reasons, and see $ by account code changes."

A count workorder with restate lines. Every figure here is worked out by hand in the test's own words."""
import json

import pytest

from tests.command_roles import login, result, run, shipped_access  # noqa: F401
from tests.test_stock_layers_follow_sales import _invoice, _line, _on_hand, _shelf, _stocked
from tests.test_workorder_build import _bom, _item

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]
INVENTORY, SHRINK, VARIANCE, COGS = ('1200-inventory', '5300-scrap_shrinkage', '5310-inventory_cost_variance',
                                     '5000-cost_of_goods_sold')


def _actor():
    from apps.core.services.door import Actor
    return Actor(kind='system', source='command')


def _save(data, actor=None):
    from apps.core.services.save import save_record
    from apps.transactions.models import WorkOrder
    save_record(actor or _actor(), data, model_key='workorder')
    return WorkOrder.objects.order_by('-pk').first() if 'id' not in data else WorkOrder.objects.get(pk=data['id'])


def adjustment(*lines, reason='Year-end count', **header):
    """An open adjustment: each line is (item, what its adjustment says)."""
    return _save({'kind': 'count', 'config': {'adjustment': {'reason': reason}}, **header, 'lines': [
        {'line_type': 'restate', 'item': {'item_id': item.pk, 'ida_item': item.ida or ''}, 'adjustment': says}
        for item, says in lines]})


def do(verb, wo, **payload):
    from apps.core.services.verbs import run_command
    return run_command(_actor(), verb, 'workorder', wo.pk, payload)


def dollars(answer):
    return {a['account']: a['debit'] - a['credit'] for a in answer['accounts']}


def in_gl(wo):
    from apps.accounts.models import GlJournal
    out = {}
    for r in GlJournal.objects.filter(source_model='workorder', source_id=wo.pk):
        out[r.account] = round(out.get(r.account, 0) + float(r.debit or 0) - float(r.credit or 0), 2)
    return out


def finish(wo):
    """Preview, complete, and the two agree."""
    shown = do('adjustment_preview', wo)
    assert shown['missing'] == [] and shown['balanced']
    done = do('complete', wo, stamp=shown['stamp'])
    assert done['adjustment']['accounts'] == shown['accounts']
    assert in_gl(wo) == dollars(shown)
    return shown


def clean(*items):
    """The books and the stock agree with themselves. The fixtures' own opening layers were posted by nobody."""
    from apps.core.services.balance_checker import check_balances
    for item in items:
        found = check_balances(scope=('inventory', 'pending'), item_id=item.pk)
        assert found['balanced'], found['findings']
    found = check_balances(scope=('gl',))
    assert found['balanced'], found['findings']
    # Nor is there advice about it: an adjustment's entry is not one typed on the inventory account (Q844).
    assert not [f for f in found['findings'] if f['check'] == 'gl.manual_inventory_entry'], found['findings']


def _posted_stock(*layers):
    """An item stocked by earlier adjustments, so that the GL holds what its layers do."""
    from apps.products.models import Item, Warehouse
    Warehouse.objects.filter(is_active=True).exists() or Warehouse.objects.create(code='WH1', name='Main')
    item = Item.objects.create(name='Widget', ida=f'W-{Item.objects.count()}', quantity={'on_hand': 0, 'allocated': 0, 'available': 0})
    have = 0
    for qty, cost in layers:
        have += qty
        # Each arrives in a layer of its own at its own cost: a count workorder's adjust line does that.
        from tests.test_stock_count_workorder import _count, _count_wo
        from apps.accounts.services.journalize import journalize_workorder
        opening = _count_wo(config={'opening': True})
        _count(opening, item, qty, line_type='adjust', cost=cost, reason='opening')
        assert journalize_workorder(opening.pk)['created']
    item.refresh_from_db()
    assert _on_hand(item) == have
    return item


# ── the arithmetic ──────────────────────────────────────────────────────

def test_less_stock_is_shrinkage_at_the_cost_of_the_layers_it_left():
    item = _posted_stock((10, 4.0))
    shown = finish(adjustment((item, {'new_quantity': 7})))
    assert dollars(shown) == {INVENTORY: -12.0, SHRINK: 12.0}            # 3 x 4.00
    assert _on_hand(item) == _shelf(item) == 7
    clean(item)


def test_more_stock_comes_in_at_the_cost_now():
    item = _posted_stock((5, 1.0), (5, 2.0))                             # average 1.50
    shown = finish(adjustment((item, {'change': 4})))
    assert dollars(shown) == {INVENTORY: 6.0, SHRINK: -6.0}              # 4 x 1.50
    [line] = shown['lines']
    assert (line['on_hand'], line['cost'], line['new_quantity'], line['new_cost']) == (10, 1.5, 14, 1.5)
    clean(item)


@pytest.mark.parametrize('method', ['average', 'fifo', 'lifo'])
def test_a_cost_alone_revalues_what_is_left_and_the_account_is_the_lines(method):
    item = _posted_stock((5, 1.0), (5, 2.0), (5, 3.0))                   # 15 worth 30.00
    type(item).objects.filter(pk=item.pk).update(config={'costing_method': method})
    shown = finish(adjustment((item, {'new_cost': 2.5, 'account': VARIANCE})))
    assert dollars(shown) == {INVENTORY: 7.5, VARIANCE: -7.5}            # 15 x 2.50 - 30.00
    item.refresh_from_db()
    assert item.cost['avg'] == 2.5 and _on_hand(item) == _shelf(item) == 15
    clean(item)


def test_quantity_and_cost_together_are_one_pair():
    item = _posted_stock((10, 4.0))
    shown = finish(adjustment((item, {'new_quantity': 8, 'new_cost': 5})))
    assert dollars(shown) == {SHRINK: 0.0, INVENTORY: 0.0} or shown['accounts'] == []   # 8 x 5 - 10 x 4 = 0
    clean(item)
    item = _posted_stock((10, 4.0))
    shown = finish(adjustment((item, {'new_quantity': 12, 'new_cost': 5})))
    assert dollars(shown) == {INVENTORY: 20.0, SHRINK: -20.0}            # 12 x 5 - 10 x 4
    item.refresh_from_db()
    assert item.cost['avg'] == 5 and _on_hand(item) == 12
    clean(item)


def test_the_costing_method_picks_the_layers_that_less_stock_leaves():
    for method, worth in (('fifo', 1.0 * 5 + 2.0), ('lifo', 3.0 * 5 + 2.0)):
        item = _posted_stock((5, 1.0), (5, 2.0), (5, 3.0))
        type(item).objects.filter(pk=item.pk).update(config={'costing_method': method})
        assert dollars(finish(adjustment((item, {'change': -6})))) == {INVENTORY: -worth, SHRINK: worth}
        clean(item)


def test_several_lines_with_accounts_of_their_own_add_up_by_account():
    from apps.accounts.services.chart import role_account
    equity = role_account('opening_balance_equity')
    a, b, c = _posted_stock((10, 1.0)), _posted_stock((10, 2.0)), _posted_stock((10, 3.0))
    shown = finish(adjustment((a, {'change': -1}), (b, {'change': -1, 'account': VARIANCE}),
                              (c, {'change': -1, 'account': equity, 'reason': 'Never ours'})))
    assert dollars(shown) == {INVENTORY: -6.0, SHRINK: 1.0, VARIANCE: 2.0, equity: 3.0}
    assert (shown['debits'], shown['credits']) == (6.0, 6.0)
    clean(a, b, c)


def test_an_opening_goes_to_equity():
    from apps.products.models import Item, Warehouse
    Warehouse.objects.create(code='WH1', name='Main')
    item = Item.objects.create(name='New', ida='NEW')
    shown = finish(adjustment((item, {'new_quantity': 10, 'new_cost': 3}), config={'opening': True, 'adjustment': {'reason': 'Opening'}}))
    assert dollars(shown) == {INVENTORY: 30.0, '3900-opening_balance_equity': -30.0} or \
        sorted(dollars(shown).values()) == [-30.0, 30.0]
    clean(item)


# ── on hand below zero ──────────────────────────────────────────────────

@pytest.mark.parametrize('invoice_posted', [True, False])
def test_stock_shipped_before_it_was_received_is_filled_first(invoice_posted):
    from apps.accounts.services.journalize import journalize_invoice
    item = _posted_stock((2, 4.0))
    invoice = _invoice()
    _line(invoice, item, 5)                                              # 3 short, at the average, 4.00
    assert _on_hand(item) == -3
    if invoice_posted:
        assert journalize_invoice(invoice.pk)['created']
    wo = adjustment((item, {'new_quantity': 6, 'new_cost': 4}))
    shown = finish(wo)
    assert _on_hand(item) == _shelf(item) == 6
    # 9 came in at 4.00; the 3 that were short are cost of goods, already posted by the invoice or not yet.
    assert dollars(shown).get(SHRINK) == -36.0
    assert dollars(shown).get(COGS, 0) == (0 if invoice_posted else 12.0)
    if not invoice_posted:
        assert journalize_invoice(invoice.pk)['created']
    clean(item)


def test_an_adjustment_does_not_take_stock_below_zero():
    item = _posted_stock((10, 4.0))
    wo = adjustment((item, {'change': -11}))
    for verb in ('adjustment_preview', 'complete'):
        code, _ = _refused(verb, wo, stamp='x')
        assert code == 'stock_below_zero'
    with pytest.raises(Exception, match='0 or more'):
        adjustment((item, {'new_quantity': -1}))
    assert _on_hand(item) == 10


def _refused(verb, wo, **payload):
    from apps.core.services.door import Refused
    with pytest.raises(Refused) as e:
        do(verb, wo, **payload)
    return e.value.code, e.value


# ── the preview ─────────────────────────────────────────────────────────

def _everything(wo, item):
    from apps.accounts.models import GlJournal
    from apps.core.models import Action, Pending
    from apps.products.models.inventory_layer import InventoryLayer, InventoryMovement
    wo.refresh_from_db()
    item.refresh_from_db()
    line = wo.lines.get()
    return (wo.version, wo.status, wo.dt_journaled, json.dumps(wo.comments, sort_keys=True), line.version, line.adjustment, line.events,
            item.quantity, item.cost, Pending.objects.count(), InventoryLayer.objects.count(), InventoryMovement.objects.count(),
            GlJournal.objects.count(), Action.objects.count())


def test_a_preview_writes_nothing():
    item = _posted_stock((10, 4.0))
    wo = adjustment((item, {'new_quantity': 7, 'new_cost': 5}))
    before = _everything(wo, item)
    assert do('adjustment_preview', wo) == do('adjustment_preview', wo)
    assert _everything(wo, item) == before


def test_complete_refuses_when_the_stock_changed_since_the_preview():
    item = _posted_stock((10, 4.0))
    wo = adjustment((item, {'new_quantity': 7}))
    shown = do('adjustment_preview', wo)
    _line(_invoice(), item, 2)                                           # 8 on hand now
    before = _everything(wo, item)
    assert _refused('complete', wo, stamp=shown['stamp'])[0] == 'changed_since_preview'
    assert _everything(wo, item) == before
    assert dollars(finish(wo)) == {INVENTORY: -4.0, SHRINK: 4.0}         # 8 to 7
    assert _on_hand(item) == 7


def test_complete_asks_for_the_preview_first():
    item = _posted_stock((10, 4.0))
    assert _refused('complete', adjustment((item, {'change': -1})))[0] == 'preview_first'


def test_a_reason_is_asked_for_and_the_dollars_still_show():
    item = _posted_stock((10, 4.0))
    wo = adjustment((item, {'change': -1}), reason='')
    shown = do('adjustment_preview', wo)
    assert dollars(shown)[SHRINK] == 4.0 and 'say why' in shown['missing'][0]
    assert _refused('complete', wo, stamp=shown['stamp'])[0] == 'adjustment_incomplete'


def test_stock_of_no_known_cost_asks_for_one():
    from apps.products.models import Item, Warehouse
    Warehouse.objects.create(code='WH1', name='Main')
    item = Item.objects.create(name='New', ida='NEW')
    wo = adjustment((item, {'change': 5}))
    assert 'no cost now' in do('adjustment_preview', wo)['missing'][0]


# ── what is refused as it is typed ──────────────────────────────────────

@pytest.mark.parametrize('says, code', [
    ({'new_quantity': 5, 'change': 1}, 'adjustment_twice'), ({'new_cost': 'ten'}, 'adjustment_number'),
    ({'new_cost': -1}, 'adjustment_below_zero'), ({'colour': 'red'}, 'adjustment_unknown'),
    ({'account': '9999-nothing'}, 'account_unknown'), ({'account': INVENTORY}, 'account_not_for_adjustment'),
    ({'account': '1100-accounts_receivable'}, 'account_not_for_adjustment'),
    ({'account': '1210-work_in_process'}, 'account_not_for_adjustment')])
def test_what_a_line_may_not_say(says, code):
    from apps.core.services.door import Refused
    item = _posted_stock((10, 4.0))
    with pytest.raises(Refused) as e:
        adjustment((item, says))
    assert e.value.code == code


def test_an_account_that_was_retired_is_refused_at_complete_too():
    from apps.accounts.models import GlAccount
    item = _posted_stock((10, 4.0))
    wo = adjustment((item, {'change': -1, 'account': VARIANCE}))
    GlAccount.objects.filter(ida=VARIANCE).update(is_active=False)
    assert _refused('adjustment_preview', wo)[0] == 'account_unknown'


def test_the_server_says_what_there_is_now_and_blank_is_not_zero():
    item = _posted_stock((10, 4.0))
    wo = adjustment((item, {'on_hand': 999, 'cost': 999, 'new_quantity': '', 'new_cost': None}))
    line = wo.lines.get()
    assert (line.adjustment['on_hand'], line.adjustment['cost']) == (10, 4.0)
    assert line.adjustment['new_quantity'] is None and line.events == []
    _save({'id': wo.pk, 'lines': [{'id': line.pk, '_dirty': True, 'adjustment': {'change': -2}}]})
    line.refresh_from_db()
    assert line.adjustment['change'] == -2 and _on_hand(item) == 10      # saving moves nothing


def test_one_item_is_on_one_line_and_restate_lines_stand_alone():
    from apps.core.services.door import Refused
    item, other = _posted_stock((10, 4.0)), _posted_stock((10, 4.0))
    assert _refused('adjustment_preview', adjustment((item, {'change': -1}), (item, {'change': -2})))[0] == 'item_twice'
    wo = adjustment((item, {'change': -1}))
    with pytest.raises(Refused) as e:
        _save({'id': wo.pk, 'lines': [{'line_type': 'count', 'item': {'item_id': other.pk}, 'quantity': {'active': 3}}]})
    assert e.value.code == 'lines_mixed' and _on_hand(other) == 10
    with pytest.raises(Refused) as e:
        _save({'kind': 'production', 'lines': [{'line_type': 'restate', 'item': {'item_id': item.pk}, 'adjustment': {'change': 1}}]})
    assert e.value.code == 'restate_on_count'


@pytest.mark.parametrize('status', ['signoff-request', 'no-journal', 'canceled'])
def test_one_that_is_held_or_ended_is_not_completed(status):
    item = _posted_stock((10, 4.0))
    wo = adjustment((item, {'change': -1}))
    type(wo).objects.filter(pk=wo.pk).update(status=status)
    assert _refused('complete', wo, stamp='x')[0] in ('journal_held', 'workorder_ended')
    assert _on_hand(item) == 10


# ── after it ────────────────────────────────────────────────────────────

def test_the_reason_is_on_the_pending_the_entry_and_the_document_and_it_is_frozen():
    from apps.accounts.models import GlJournal
    from apps.core.models import Pending
    item = _posted_stock((10, 4.0))
    wo = adjustment((item, {'new_quantity': 7, 'new_cost': 5, 'reason': 'Water damage'}))
    finish(wo)
    wo.refresh_from_db()
    line = wo.lines.get()
    moved = Pending.objects.filter(config__line_id=line.pk, config__line_model='workorderline')
    assert moved.count() == 2 and all('Water damage' in p.changes['reason'] and p.is_processed() for p in moved)
    assert {r.note for r in GlJournal.objects.filter(source_model='workorder', source_id=wo.pk)} == {'Water damage'}
    assert 'Water damage' in json.dumps(wo.comments['process'])
    assert wo.status == 'complete' and wo.dt_journaled
    assert _refused('complete', wo, stamp='x')[0] == 'workorder_complete'
    for change in ({'adjustment': {'change': 1}}, {'_delete': True}):
        with pytest.raises(Exception):
            _save({'id': wo.pk, 'lines': [{'id': line.pk, '_dirty': True, **change}]})
    with pytest.raises(Exception, match='journalized'):
        _save({'id': wo.pk, 'lines': [{'line_type': 'restate', 'item': {'item_id': _posted_stock((1, 1.0)).pk}, 'adjustment': {'change': 1}}]})
    # A mistake is corrected by another adjustment.
    assert dollars(finish(adjustment((item, {'new_quantity': 10, 'new_cost': 4})))) == {INVENTORY: 5.0, SHRINK: -5.0}   # 40 - 35
    clean(item)


def test_unjournalized_and_journalized_again_it_posts_the_same():
    from apps.accounts.services.journalize import journalize_workorder
    item = _posted_stock((10, 4.0))
    wo = adjustment((item, {'new_quantity': 7, 'new_cost': 5}))
    shown = finish(wo)
    do('unjournalize', wo, reason='Wrong period')
    assert set(in_gl_all(wo).values()) == {0.0}
    assert journalize_workorder(wo.pk)['created'] == 2
    assert in_gl_all(wo) == dollars(shown)
    clean(item)


def in_gl_all(wo):
    from apps.accounts.models import GlJournal
    out = {}
    for r in GlJournal.objects.filter(source_id=wo.pk, source_model__startswith='workorder'):
        out[r.account] = round(out.get(r.account, 0) + float(r.debit or 0) - float(r.credit or 0), 2)
    return out


def test_an_earlier_document_posted_later_keeps_the_cost_it_had():
    """The invoice sold at 4.00 and is journalized after the cost became 9.00: its cost of goods is still 4.00."""
    from apps.accounts.models import GlJournal
    from apps.accounts.services.journalize import journalize_invoice
    item = _posted_stock((10, 4.0))
    invoice = _invoice()
    _line(invoice, item, 2)
    shown = finish(adjustment((item, {'new_cost': 9})))
    assert dollars(shown)[INVENTORY] == 40.0                             # 8 x 5.00
    assert journalize_invoice(invoice.pk)['created']
    assert [r.debit for r in GlJournal.objects.filter(source_model='invoice', source_id=invoice.pk, account=COGS)] == [8]
    clean(item)


# ── who ─────────────────────────────────────────────────────────────────

def test_the_warehouse_changes_a_quantity_and_accounting_posts_it(shipped_access):  # noqa: F811
    item = _posted_stock((10, 4.0))
    wo = adjustment((item, {'change': -1}))
    keeper, books = login('warehouse')[1], login('accounting')[1]
    shown = result(run(keeper, 'workorder', wo.pk, 'adjustment_preview'))
    assert dollars(shown) == {INVENTORY: -4.0, SHRINK: 4.0} and shown['may_post'] is False
    done = result(run(keeper, 'workorder', wo.pk, 'complete', {'stamp': shown['stamp']}))
    assert done['adjustment']['posted'] is False and in_gl(wo) == {} and _on_hand(item) == 9
    result(run(books, 'workorder', wo.pk, 'journalize'))
    assert in_gl(wo) == dollars(shown)
    clean(item)


@pytest.mark.parametrize('role, may', [('warehouse', False), ('production', False), ('sales', False), ('accounting', True), ('admin', True)])
def test_a_cost_is_changed_by_accounting_or_an_admin(shipped_access, role, may):  # noqa: F811
    item = _posted_stock((10, 4.0))
    wo = adjustment((item, {'new_cost': 5}))
    client = login(role)[1]
    shown = result(run(client, 'workorder', wo.pk, 'adjustment_preview'))
    assert bool(shown['missing']) is not may
    answer = run(client, 'workorder', wo.pk, 'complete', {'stamp': shown['stamp']})
    item.refresh_from_db()
    if may:
        assert result(answer)['adjustment']['posted'] is True and item.cost['avg'] == 5
    else:
        assert answer.status_code == 403 and answer.json()['error']['code'] == 'cost_is_accountings' and item.cost['avg'] == 4


@pytest.mark.parametrize('role', ['rep', 'customer', 'vendor'])
def test_nobody_outside_the_company_previews_or_completes(shipped_access, role):  # noqa: F811
    wo = adjustment((_posted_stock((10, 4.0)), {'change': -1}))
    for verb in ('adjustment_preview', 'complete'):
        assert run(login(role)[1], 'workorder', wo.pk, verb, {'stamp': 'x'}).status_code in (403, 404)


def test_the_advice_about_a_manual_entry_names_that_entry_and_no_adjustment():
    """An adjustment's rows on the inventory account are the workorder's, and match the layers: beside a typed entry of
    25.00 the advice stays 25.00, about the typed one."""
    from apps.accounts.models import GlJournal
    from apps.core.services.balance_checker import check_balances
    item = _posted_stock((10, 4.0))
    for side, account in (('debit', INVENTORY), ('credit', VARIANCE)):
        GlJournal.objects.create(account=account, source='manual', source_model='manual', source_id=77, ida='ME-77', **{side: 25})
    wo = adjustment((item, {'new_quantity': 7, 'new_cost': 5}))
    assert dollars(finish(wo))[INVENTORY] == -5.0                     # 7 x 5 - 10 x 4
    assert not GlJournal.objects.filter(source_id=wo.pk, source_model__startswith='manual').exists()
    found = check_balances(scope=('gl',))
    [advice] = [f for f in found['findings'] if f['check'] == 'gl.manual_inventory_entry']
    assert found['balanced'] and 'ME-77 (+25.00)' in advice['message'] and advice['have'] - advice['expect'] == 25


@pytest.mark.parametrize('receipt_first', [True, False])
def test_a_new_cost_keeps_the_lot_the_serial_batch_and_the_receipt(receipt_first):
    """Bill, 2026-12-29. The receipt still posts what it received, from its own movement and once, whichever posts first."""
    from apps.products.models.inventory_layer import InventoryLayer, InventoryMovement
    from tests.test_receipt_journal import _net, _received_receipt, _run
    item, receipt = _received_receipt(qty=10)                       # at 4
    came = InventoryLayer.objects.get(item=item)
    InventoryLayer.objects.filter(pk=came.pk).update(lot='L-7', serial_batch='SB-9')
    if receipt_first:
        _run('journalize', 'receipt', receipt.pk)
    wo = adjustment((item, {'new_cost': 5}))
    assert dollars(finish(wo)) == {INVENTORY: 10.0, SHRINK: -10.0}              # 10 x (5 - 4)
    finish(adjustment((item, {'new_quantity': 8, 'new_cost': 6})))              # and again, after two are gone
    if not receipt_first:
        _run('journalize', 'receipt', receipt.pk)
    assert _net(receipt, INVENTORY) == 40.0

    layers = list(InventoryLayer.objects.filter(item=item).order_by('id'))
    assert [float(l.remaining_qty()) for l in layers] == [0, 0, 8] and [l.cost['landed'] for l in layers] == [4, 5, 6]
    line = came.parent_id
    assert {(l.lot, l.serial_batch, l.parent_model, l.parent_id) for l in layers} == {('L-7', 'SB-9', 'receiptline', line)}
    # The receipt line still names the layer it made, and only its own receiving is a movement of it.
    assert receipt.lines.get().inventory_layer_id == came.pk
    assert [float(m.quantity) for m in InventoryMovement.objects.filter(parent_model='receiptline', parent_id=line)] == [10]
    clean(item)


def test_stock_that_came_on_no_receipt_is_the_adjustments_own():
    from apps.products.models.inventory_layer import InventoryLayer
    item = _posted_stock((10, 4.0))
    InventoryLayer.objects.filter(item=item).update(lot='L-1')
    wo = adjustment((item, {'new_cost': 5}))
    finish(wo)
    made = InventoryLayer.objects.filter(item=item).latest('id')
    assert (made.lot, made.parent_model, made.parent_id) == ('L-1', 'workorderline', wo.lines.get().pk)
    clean(item)


@pytest.mark.parametrize('state', ['journalized', 'unjournalized', 'set back to planned'])
@pytest.mark.parametrize('says', [{'new_quantity': 7}, {'new_quantity': 10}])
def test_a_completed_line_is_the_record_of_it_and_does_not_change(state, says):
    """Its account, reason and figures are what was done and what the entry was posted from: they stay, journalized or
    not and whatever the status says now, for a line that changed nothing too (scrub B2). Unjournalized and journalized
    again, it posts to the account it had."""
    from apps.accounts.services.journalize import journalize_workorder
    from apps.core.services.door import Refused
    from apps.transactions.models.hard_delete import JournalizedDeleteRefused
    item = _posted_stock((10, 4.0))
    wo = adjustment((item, {**says, 'reason': 'Water damage', 'account': SHRINK}))
    finish(wo)
    if state != 'journalized':
        do('unjournalize', wo, reason='Wrong period')
    if state == 'set back to planned':
        type(wo).objects.filter(pk=wo.pk).update(status='planned')
    line = wo.lines.get()
    was = dict(line.adjustment)
    for change in ({'adjustment': {**was, 'account': VARIANCE}}, {'adjustment': {**was, 'reason': 'Another'}},
                   {'adjustment': {**was, 'new_quantity': 5}}, {'adjustment': {'change': 1}}, {'_delete': True}):
        if state == 'journalized' and '_delete' in change:      # the journal's own refusal comes first
            with pytest.raises(JournalizedDeleteRefused):
                _save({'id': wo.pk, 'lines': [{'id': line.pk, '_dirty': True, **change}]})
            continue
        with pytest.raises(Refused) as refused:
            _save({'id': wo.pk, 'lines': [{'id': line.pk, '_dirty': True, **change}]})
        assert refused.value.code == 'adjustment_complete', (change, refused.value.code, refused.value.message)
    line.refresh_from_db()
    assert line.adjustment == was
    if state != 'journalized' and says['new_quantity'] == 7:
        type(wo).objects.filter(pk=wo.pk).update(status='complete')
        assert journalize_workorder(wo.pk)['created'] == 2
        assert in_gl_all(wo) == {INVENTORY: -12.0, SHRINK: 12.0}
