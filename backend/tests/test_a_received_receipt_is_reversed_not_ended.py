"""Bill, Q834: "I do not think we should allow a posted receipt or the workorder for that receipt to be deleted, voided or
canceled. They must be reversed." The refusal names the way back, and the way back is run here to the end: stock, what is
owed and the GL at nothing."""
from collections import defaultdict

import pytest
from django.db import transaction

from apps.accounts.models import GlJournal, Ledger
from apps.core.models import Log
from apps.core.services.balance_checker import check_balances
from apps.core.services.delete import delete_record
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.core.services.verbs import run_command
from apps.transactions.models import Purchase, PurchaseLine, Receipt, ReceiptLine, WorkOrder
from apps.transactions.services.validate_status import COMPLETING
from tests.test_receipt_line_stock_d10 import _received, _stock
from tests.test_stock_count_workorder import _count, _count_wo
from tests.test_stock_layers_follow_sales import _stocked
from tests.test_what_keeps_a_document_out_of_the_gl import _document, admin  # noqa: F401
from tests.test_workorder_build import _run, _wo, cart  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]
ENDS = ('void', 'canceled', 'delete', ' Void ')
#: The rest of the words that say it did not happen (validate_status.NEGATING): no shipped list has them, and they say it all the same.
ALSO = ('rejected', 'cancelled', 'voided', 'declined', 'deleted')


def _receipt(admin):  # noqa: F811
    """5 received at 10.00 on a purchase of 5, through the door."""
    item, line, _ = _received(qty=5, ordered=5)
    save_record(admin, {'id': line.receipt_id, 'lines': [{'id': line.pk, '_dirty': True, 'cost': {'unit': 10}}]}, model_key='receipt')
    return item, line, Receipt.objects.get(pk=line.receipt_id)


def _status(actor, document, status, **more):
    save_record(actor, {'id': document.pk, 'status': status, **more}, model_key=document._meta.model_name)
    document.refresh_from_db()


def _refusals(actor, document):
    """What each way of ending it answers; nothing of it may change."""
    kind, was, said = document._meta.model_name, document.status, []
    ways = [lambda s=s: _status(actor, document, s) for s in (*ENDS, *ALSO)] + [lambda: delete_record(actor, kind, document.pk)]
    if kind == 'workorder':
        ways.append(lambda: run_command(actor, 'close', kind, document.pk, {'status': 'canceled', 'reason': 'not wanted'}))
    for way in ways:
        with pytest.raises(Refused) as refused:
            way()
        assert (refused.value.status, refused.value.code) == (409, 'must_be_reversed')
        said.append(refused.value.message)
    document.refresh_from_db()
    assert document.status == was
    return said


def _gl():
    net = defaultdict(float)
    for row in GlJournal.objects.all():
        net[row.account] += float(row.debit or 0) - float(row.credit or 0)
    return {account: round(value, 2) for account, value in net.items() if round(value, 2)}


def _owed(vendor):
    vendor.refresh_from_db()
    return vendor.financial['vendor']['balances']['due']


@pytest.mark.parametrize('posted', [False, True])
def test_a_received_receipt_is_not_ended_and_is_told_how_it_is_reversed(admin, posted):  # noqa: F811
    item, line, receipt = _receipt(admin)
    if posted:
        run_command(admin, 'journalize', 'receipt', receipt.pk, {})
        receipt.refresh_from_db()
    for message in _refusals(admin, receipt):
        assert 'set received to 0 on each line' in message
        assert ('unjournalize it, with a reason' in message) == posted and 'unapply' not in message
    assert _stock(item) == (5, 5, 0) and _owed(receipt.vendor) == 50
    tried = Log.objects.get(purpose='refused-edit', model_name='receipt', record_id=receipt.pk)   # the delete, as before
    assert tried.config['details']['code'] == 'must_be_reversed'


def test_the_way_back_leaves_no_stock_no_debt_and_no_entry(admin):  # noqa: F811
    item, line, receipt = _receipt(admin)
    run_command(admin, 'journalize', 'receipt', receipt.pk, {})
    assert (_stock(item), _owed(receipt.vendor)) == ((5, 5, 0), 50)
    assert _gl() == {'1200-inventory': 50, '2000-accounts_payable': -50}
    run_command(admin, 'unjournalize', 'receipt', receipt.pk, {'reason': 'never arrived'})
    assert 'unjournalize' not in _refusals(admin, Receipt.objects.get(pk=receipt.pk))[0]       # one step fewer to name
    save_record(admin, {'id': receipt.pk, 'lines': [{'id': line.pk, '_dirty': True, 'quantity': {'active': 0}}]}, model_key='receipt')
    line.refresh_from_db()
    assert _stock(item) == (0, 0, 5) and float(line.inventory_layer.remaining_qty()) == 0        # the 5 are on order again
    assert _owed(receipt.vendor) == 0 and not Ledger.objects.filter(value_available__gt=0).exists() and _gl() == {}
    receipt.refresh_from_db()
    _status(admin, receipt, 'canceled')
    result = check_balances()
    assert receipt.status == 'canceled' and result['balanced'] and not result['findings'], result['findings']
    delete_record(admin, 'receipt', receipt.pk)
    assert not Receipt.objects.exists() and _stock(item) == (0, 0, 5) and check_balances()['balanced']


def test_the_lines_and_the_status_may_go_in_one_save(admin):  # noqa: F811
    item, line, receipt = _receipt(admin)
    _status(admin, receipt, 'canceled', lines=[{'id': line.pk, '_dirty': True, 'quantity': {'active': 0}}])
    assert receipt.status == 'canceled' and _stock(item) == (0, 0, 5) and _owed(receipt.vendor) == 0


def test_a_paid_receipt_says_to_take_the_payment_off_first(admin):  # noqa: F811
    item, line, receipt = _receipt(admin)
    run_command(admin, 'add_cash', 'receipt', receipt.pk, {'amount': 50, 'method': 'check'})
    receipt.refresh_from_db()
    assert receipt.totals['paid'] == 50
    message = _refusals(admin, receipt)[0]
    assert message.index('unapply') < message.index('set received to 0')
    [application] = run_command(admin, 'applied', 'receipt', receipt.pk, {})['applications']
    run_command(admin, 'unapply', 'receipt', receipt.pk, {'application': application['application'], 'reason': 'goes back'})
    save_record(admin, {'id': receipt.pk, 'lines': [{'id': line.pk, '_dirty': True, 'quantity': {'active': 0}}]}, model_key='receipt')
    _status(admin, receipt, 'void')
    receipt.vendor.refresh_from_db()
    assert receipt.status == 'void' and _stock(item) == (0, 0, 5) and check_balances()['balanced']


def test_a_receipt_that_received_nothing_ends_as_before(admin):  # noqa: F811
    item, line, _ = _received(qty=5, ordered=10)
    empty = Receipt.objects.create(vendor_id=line.receipt.vendor_id, terms='N30', parent_model='purchase', parent_id=line.receipt.parent_id)
    ReceiptLine.objects.create(receipt=empty, item=line.item, quantity={'active': 0, 'staged': 5}, warehouse_id=line.warehouse_id)
    for status in ('void', 'canceled', 'delete'):
        _status(admin, empty, status)
        assert empty.status == status
    delete_record(admin, 'receipt', empty.pk)
    assert not Receipt.objects.filter(pk=empty.pk).exists()


def test_a_receipt_is_not_made_at_an_ended_status_with_goods(admin):  # noqa: F811
    item, line, receipt = _receipt(admin)
    with pytest.raises(Refused) as refused:
        save_record(Actor.system(), {'vendor_id': receipt.vendor_id, 'terms': 'N30', 'status': 'canceled', 'lines': [
            {'item': line.item, 'quantity': {'active': 5, 'staged': 5}, 'cost': {'unit': 10}, 'warehouse_id': line.warehouse_id}]},
            model_key='receipt')
    assert refused.value.code == 'must_be_reversed' and Receipt.objects.count() == 1


@pytest.mark.parametrize('mark', [{'_dirty': False}, {'_dirty': 'false'}, {'_dirty': 0}, {}])
@pytest.mark.parametrize('status', ['canceled', 'void', 'rejected'])
def test_a_line_that_is_not_saved_is_not_believed(admin, status, mark):  # noqa: F811
    """The payload said received 0 on a line the save skips: the 5 stayed in stock and the receipt was canceled."""
    item, line, receipt = _receipt(admin)
    was = receipt.status
    try:
        _status(admin, receipt, status, lines=[{'id': line.pk, **mark, 'quantity': {'active': 0}}])
    except Refused as refused:
        assert (refused.status, refused.code) == (409, 'must_be_reversed')
    receipt.refresh_from_db()
    line.refresh_from_db()
    held = line.quantity['active']                                     # an unmarked line may be saved: then nothing stands
    assert (receipt.status, held, _stock(item)) in ((was, 5, (5, 5, 0)), (status, 0, (0, 0, 5)))
    if mark:
        assert receipt.status == was


@pytest.mark.parametrize('status', [*ENDS, *ALSO])
def test_a_receipt_that_has_ended_receives_nothing_and_is_not_journalized(admin, status):  # noqa: F811
    item, line, receipt = _receipt(admin)
    receive = lambda qty: save_record(admin, {'id': receipt.pk, 'lines': [  # noqa: E731
        {'id': line.pk, '_dirty': True, 'quantity': {'active': qty}}]}, model_key='receipt')
    receive(0)
    _status(admin, receipt, status)
    with pytest.raises(Refused) as refused:
        receive(5)
    assert (refused.value.status, refused.value.code) == (409, 'receipt_ended') and 'Make a new receipt' in refused.value.message
    line.refresh_from_db()
    assert line.quantity['active'] == 0 and _stock(item) == (0, 0, 5) and _owed(receipt.vendor) == 0      # all of it rolled back
    with pytest.raises(Refused) as refused:
        run_command(admin, 'journalize', 'receipt', receipt.pk, {})
    assert refused.value.code == 'journal_held' and 'make a new receipt' in refused.value.message and _gl() == {}


def test_one_that_ended_with_its_goods_in_takes_a_comment_and_gives_its_goods_back(admin):  # noqa: F811
    item, line, receipt = _receipt(admin)
    Receipt.objects.filter(pk=receipt.pk).update(status='canceled')             # as before the rule
    save_record(admin, {'id': receipt.pk, 'purpose': 'looked at'}, model_key='receipt')
    for qty, code in ((7, 'receipt_ended'), (0, None)):
        try:
            save_record(admin, {'id': receipt.pk, 'lines': [{'id': line.pk, '_dirty': True, 'quantity': {'active': qty}}]}, model_key='receipt')
            assert code is None
        except Refused as refused:
            assert refused.code == code
    assert _stock(item) == (0, 0, 5) and check_balances()['balanced']


# ── the workorder ──

@pytest.mark.parametrize('through', ['workorder', 'purchase'])
def test_the_workorder_for_a_received_receipt_waits_for_its_reversal(admin, through):  # noqa: F811
    item, line, receipt = _receipt(admin)
    wo = WorkOrder.objects.create(status='planned')
    if through == 'workorder':
        Receipt.objects.filter(pk=receipt.pk).update(parent_model='workorder', parent_id=wo.pk)
    else:
        Purchase.objects.filter(pk=receipt.parent_id).update(parent_model='workorder', parent_id=wo.pk)
    for message in _refusals(admin, wo):
        assert f'on receipt {receipt.ida}' in message and 'set received to 0' in message
    if through == 'purchase':
        save_record(admin, {'id': receipt.pk, 'lines': [{'id': line.pk, '_dirty': True, 'quantity': {'active': 0}}]}, model_key='receipt')
        _status(admin, wo, 'canceled')
        assert wo.status == 'canceled'


@pytest.mark.parametrize('posted', [False, True])
@pytest.mark.parametrize('how', ['purchase deleted', 'purchase unlinked', 'purchase moved', 'receipt unlinked', 'receipt moved'])
def test_the_link_to_the_workorder_is_not_cut_while_goods_are_in(admin, how, posted):  # noqa: F811
    """Each of these was allowed, and then the workorder for the received receipt could be canceled and deleted."""
    item, line, receipt = _receipt(admin)
    wo = WorkOrder.objects.create(status='planned')
    cut, act = how.split()
    if cut == 'receipt':
        Receipt.objects.filter(pk=receipt.pk).update(parent_model='workorder', parent_id=wo.pk)
        document = Receipt.objects.get(pk=receipt.pk)
    else:
        Purchase.objects.filter(pk=receipt.parent_id).update(parent_model='workorder', parent_id=wo.pk)
        document = Purchase.objects.get(pk=receipt.parent_id)
    if posted:
        run_command(admin, 'journalize', 'receipt', receipt.pk, {})
    away = {'unlinked': {'parent_model': '', 'parent_id': None}, 'moved': {'parent_id': wo.pk + 999}}
    def do():  # noqa: E306
        if act == 'deleted':
            delete_record(admin, cut, document.pk)
        else:
            save_record(admin, {'id': document.pk, **away[act]}, model_key=cut)
    with pytest.raises(Refused) as refused:
        do()
    assert (refused.value.status, refused.value.code) == (409, 'must_be_reversed')
    assert 'set received to 0' in refused.value.message and ('unjournalize' in refused.value.message) == posted
    document.refresh_from_db()
    assert (document.parent_model, document.parent_id) == ('workorder', wo.pk)
    _refusals(admin, wo)
    if posted:
        run_command(admin, 'unjournalize', 'receipt', receipt.pk, {'reason': 'back'})
    if cut == 'purchase':                       # reversed, it may be cut
        save_record(admin, {'id': receipt.pk, 'lines': [{'id': line.pk, '_dirty': True, 'quantity': {'active': 0}}]}, model_key='receipt')
        do()


def test_a_purchase_whose_goods_are_in_is_not_ended_and_may_be_closed(admin):  # noqa: F811
    item, line, receipt = _receipt(admin)
    purchase = Purchase.objects.get(pk=receipt.parent_id)
    Receipt.objects.filter(pk=receipt.pk).update(parent_model='', parent_id=None)       # its lines still say where they came from
    ways = [lambda s=s: _status(admin, purchase, s) for s in (*ENDS, 'cancelled', 'voided', 'rejected')]
    ways += [lambda: delete_record(admin, 'purchase', purchase.pk),
             lambda: run_command(admin, 'close', 'purchase', purchase.pk, {'status': 'canceled', 'reason': 'x'})]
    for way in ways:
        with pytest.raises(Refused) as refused:
            way()
        assert refused.value.code == 'must_be_reversed' and f'on receipt {receipt.ida}' in refused.value.message
    _status(admin, purchase, 'closed')
    save_record(admin, {'id': purchase.pk, 'purpose': 'a note'}, model_key='purchase')
    assert purchase.status == 'closed'


@pytest.mark.parametrize('posted', [False, True])
def test_with_its_goods_in_it_may_be_finished(admin, posted):  # noqa: F811
    """Closed, complete, archived and the like say it finished normally: the receipt, its purchase and its workorder take
    them, and what stands is unchanged."""
    item, line, receipt = _receipt(admin)
    wo = WorkOrder.objects.create(status='planned')
    purchase = Purchase.objects.get(pk=receipt.parent_id)
    Purchase.objects.filter(pk=purchase.pk).update(parent_model='workorder', parent_id=wo.pk)
    if posted:
        run_command(admin, 'journalize', 'receipt', receipt.pk, {})
    for document in (receipt, purchase, wo):
        document.refresh_from_db()
        for status in sorted(COMPLETING):
            _status(admin, document, status)
            assert document.status == status
            _status(admin, document, 'planned')
        _status(admin, document, 'closed')
    assert _stock(item) == (5, 5, 0) and _owed(receipt.vendor) == 50 and not check_balances()['findings']


@pytest.mark.parametrize('posted', [False, True])
def test_a_workorder_whose_work_was_done_is_not_ended(admin, cart, posted):  # noqa: F811
    wo, line = _wo(cart['cart'], 10)
    _run('expand', wo, line_id=line.pk, depth=0)
    _run('complete', wo)
    if posted:
        _run('journalize', wo)
    wo.refresh_from_db()
    said = _refusals(admin, wo)
    assert all('make a negative workorder' in m and f'parent_id {wo.pk}' in m and 'count workorder' not in m for m in said)


def test_a_count_that_moved_stock_is_not_ended(admin):  # noqa: F811
    item, _ = _stocked()
    wo = _count_wo()
    _count(wo, item, 18)
    wo.refresh_from_db()
    assert all('count workorder' in message for message in _refusals(admin, wo))       # a count is put right by a count


def test_a_workorder_not_started_ends_as_before(admin, cart):  # noqa: F811
    for end in (lambda wo: _status(admin, wo, 'canceled'),
                lambda wo: run_command(admin, 'close', 'workorder', wo.pk, {'status': 'canceled', 'reason': 'not wanted'})):
        wo, _ = _wo(cart['cart'], 10)
        end(wo)
        wo.refresh_from_db()
        assert wo.status == 'canceled'
    delete_record(admin, 'workorder', wo.pk)
    assert not WorkOrder.objects.filter(pk=wo.pk).exists()


# ── ended first, and the goods after ──

def _receive(actor, line, qty):
    save_record(actor, {'id': line.receipt_id, 'lines': [{'id': line.pk, '_dirty': True, 'quantity': {'active': qty}}]}, model_key='receipt')


@pytest.mark.parametrize('word', ['void', 'canceled', 'delete', 'rejected', ' Cancelled '])
@pytest.mark.parametrize('what', ['purchase', 'workorder', 'workorder of its own'])
def test_goods_are_not_received_for_what_did_not_happen(admin, what, word):  # noqa: F811
    item, line, receipt = _receipt(admin)
    purchase, wo = Purchase.objects.get(pk=receipt.parent_id), WorkOrder.objects.create(status='planned')
    if what == 'workorder of its own':
        Receipt.objects.filter(pk=receipt.pk).update(parent_model='workorder', parent_id=wo.pk)
    else:
        Purchase.objects.filter(pk=purchase.pk).update(parent_model='workorder', parent_id=wo.pk)
    _receive(admin, line, 0)
    source = purchase if what == 'purchase' else wo
    _status(admin, source, word)
    with pytest.raises(Refused) as refused:
        _receive(admin, line, 5)
    assert (refused.value.status, refused.value.code) == (409, 'source_ended') and 'back to released' in refused.value.message
    assert _stock(item)[0] == 0 and _owed(receipt.vendor) == 0
    save_record(admin, {'id': receipt.pk, 'purpose': 'a note'}, model_key='receipt')                 # it still takes a note
    _status(admin, source, 'planned')                                                                # the way it names
    _receive(admin, line, 5)
    assert _stock(item) == (5, 5, 0)


def test_no_receipt_is_made_from_a_canceled_purchase(admin):  # noqa: F811
    item, line, receipt = _receipt(admin)
    purchase = Purchase.objects.get(pk=receipt.parent_id)
    _receive(admin, line, 0)
    _status(admin, purchase, 'canceled')
    with pytest.raises(Refused) as refused:
        run_command(admin, 'to_receipt', 'purchase', purchase.pk, {})
    assert refused.value.code == 'source_ended' and Receipt.objects.count() == 1 and _stock(item) == (0, 0, 5)
    _status(admin, purchase, 'closed')                                          # finished, and more of it came
    run_command(admin, 'to_receipt', 'purchase', purchase.pk, {})
    assert _stock(item) == (5, 5, 0)


def test_a_lock_does_not_hide_that_the_purchase_was_canceled(admin):  # noqa: F811
    item, line, receipt = _receipt(admin)
    purchase = Purchase.objects.get(pk=receipt.parent_id)
    _receive(admin, line, 0)
    _status(admin, purchase, 'canceled')
    run_command(admin, 'lock', 'purchase', purchase.pk, {'reason': 'x'})
    with pytest.raises(Refused) as refused:
        _receive(admin, line, 5)
    assert refused.value.code == 'source_ended'


def test_the_balance_check_lists_a_canceled_purchase_with_its_goods_in(admin):  # noqa: F811
    item, line, receipt = _receipt(admin)
    Purchase.objects.filter(pk=receipt.parent_id).update(status='canceled')     # as before the rule
    [found] = [f for f in check_balances()['findings'] if f['check'] == 'document.ended_but_standing']
    assert (found['model'], found['record_id']) == ('purchase', receipt.parent_id) and f'on receipt {receipt.ida}' in found['message']


# ── the purchase line that was received ──

def test_a_received_purchase_line_is_not_deleted_cut_or_changed(admin):  # noqa: F811
    item, line, receipt = _receipt(admin)
    from apps.products.models import Item
    from apps.transactions.models.base_line_model import line_item_id
    other = Item.objects.create(sku='OTHER', name='Other')
    bought = PurchaseLine.objects.get(purchase_id=receipt.parent_id)
    names = (bought.item_fk_id, bought.item)
    assert line_item_id(bought) == item.pk

    def save(**change):
        save_record(admin, {'id': receipt.parent_id, 'lines': [{'id': bought.pk, '_dirty': True, **change}]}, model_key='purchase')
    with pytest.raises(Refused) as refused:                                     # not as a record of its own at all
        delete_record(admin, 'purchase_line', bought.pk)
    assert (refused.value.status, refused.value.code) == (405, 'line_through_document')
    ways = {'deleted': [lambda: save(_delete=True),
                        lambda: PurchaseLine.objects.filter(pk=bought.pk).delete()],
            'cut': [lambda q=q: save(quantity={'active': q}) for q in (4, 0, -5)],
            'changed to another item': [lambda: save(item={'item_id': other.pk}), lambda: save(item_fk_id=other.pk)]}
    for act, tries in ways.items():
        for way in tries:
            with pytest.raises(Refused) as refused, transaction.atomic():
                way()
            assert (refused.value.status, refused.value.code) == (409, 'must_be_reversed'), refused.value.message
            assert f'Not {act}: 5 of' in refused.value.message and f'on receipt {receipt.ida}' in refused.value.message
    bought.refresh_from_db()
    assert bought.quantity['active'] == 5 and (bought.item_fk_id, bought.item) == names and _stock(item) == (5, 5, 0)
    save(quantity={'active': 7})                                                # more may be ordered, and that taken back
    save(quantity={'active': 5})
    _receive(admin, line, 0)                                                    # the way it names
    save(quantity={'active': 3})
    save(_delete=True)
    assert _stock(item) == (0, 0, 0) and check_balances()['balanced']


def test_one_shipped_over_its_purchase_still_takes_a_save(admin):  # noqa: F811
    item, line, receipt = _receipt(admin)
    _receive(admin, line, 8)
    bought = PurchaseLine.objects.get(purchase_id=receipt.parent_id)
    save_record(admin, {'id': receipt.parent_id, 'lines': [{'id': bought.pk, '_dirty': True, 'cost': {'unit': 11}}]}, model_key='purchase')
    run_command(admin, 'close', 'purchase', receipt.parent_id, {'status': 'complete', 'reason': 'all in'})


def test_a_receipt_line_with_goods_stays_on_its_purchase_line(admin):  # noqa: F811
    """A receipt for purchase A may hold a line of purchase B: that line is all that says B's goods came in."""
    from apps.products.models import Warehouse
    item, line, receipt = _receipt(admin)
    Warehouse.objects.update(code='OLD')
    _, theirs, second = _receipt(admin)
    b = Purchase.objects.get(pk=second.parent_id)
    wo = WorkOrder.objects.create(status='planned')
    Purchase.objects.filter(pk=b.pk).update(parent_model='workorder', parent_id=wo.pk)
    Receipt.objects.filter(pk=second.pk).update(parent_id=receipt.parent_id)
    was = ReceiptLine.objects.get(pk=theirs.pk).parent_line_id
    for away in (ReceiptLine.objects.get(pk=line.pk).parent_line_id, {'mode': 'delete'}, None):
        try:
            save_record(admin, {'id': second.pk, 'lines': [{'id': theirs.pk, '_dirty': True, 'parent_line_id': away}]}, model_key='receipt')
        except Refused as refused:
            assert refused.code in ('must_be_reversed', 'invalid_field', 'transaction_denied'), refused.message
        assert ReceiptLine.objects.get(pk=theirs.pk).parent_line_id == was
    with pytest.raises(Refused) as refused:
        save_record(admin, {'id': b.pk, 'lines': [{'id': was, '_delete': True}]}, model_key='purchase')
    assert refused.value.code == 'must_be_reversed'
    _refusals(admin, b)
    _refusals(admin, wo)


# ── made inactive ──

@pytest.mark.parametrize('kind', ['receipt', 'purchase', 'workorder'])
def test_one_that_stands_is_not_made_inactive(admin, kind):  # noqa: F811
    item, line, receipt = _receipt(admin)
    purchase, wo = Purchase.objects.get(pk=receipt.parent_id), WorkOrder.objects.create(status='planned')
    Purchase.objects.filter(pk=purchase.pk).update(parent_model='workorder', parent_id=wo.pk)
    document = {'receipt': receipt, 'purchase': purchase, 'workorder': wo}[kind]
    with pytest.raises(Refused) as refused:
        save_record(admin, {'id': document.pk, 'is_active': False}, model_key=kind)
    assert (refused.value.status, refused.value.code) == (409, 'must_be_reversed') and 'Not made inactive' in refused.value.message
    document.refresh_from_db()
    assert document.is_active and _stock(item)[0] == 5
    type(document).objects.filter(pk=document.pk).update(is_active=False)       # as before the rule
    [found] = [f for f in check_balances()['findings'] if f['check'] == 'document.ended_but_standing']
    assert (found['model'], found['record_id'], found['field']) == (kind, document.pk, 'is_active')
    assert 'is not active, so no window opens it, but it still stands. Have whoever keeps the database set is_active on it first.' in found['message']
    type(document).objects.filter(pk=document.pk).update(is_active=True)        # the way it names
    _receive(admin, line, 0)
    save_record(admin, {'id': document.pk, 'is_active': False}, model_key=kind)


# ── what ended before the rule ──

@pytest.mark.parametrize('status', ['void', 'canceled', 'delete'])
def test_the_balance_check_lists_what_ended_with_its_goods_in(admin, status):  # noqa: F811
    item, line, receipt = _receipt(admin)
    wo, empty = _document('workorder', status), Receipt.objects.create(status=status)
    assert not [f for f in check_balances()['findings'] if f['model'] == 'receipt']
    run_command(admin, 'journalize', 'receipt', receipt.pk, {})
    Receipt.objects.filter(pk=receipt.pk).update(status=status)
    result = check_balances()
    found = {(f['model'], f['record_id']): f['message'] for f in result['findings'] if f['check'] == 'document.ended_but_standing'}
    assert set(found) == {('receipt', receipt.pk), ('workorder', wo.pk)} and (empty.pk, 'receipt') not in found
    assert result['balanced']                                                   # advice: the books hold what moved
    assert 'back to released first' in found[('receipt', receipt.pk)]
    _status(admin, receipt, 'released')                                         # and that way is open
    run_command(admin, 'unjournalize', 'receipt', receipt.pk, {'reason': 'ended by mistake'})
    save_record(admin, {'id': receipt.pk, 'lines': [{'id': line.pk, '_dirty': True, 'quantity': {'active': 0}}]}, model_key='receipt')
    _status(admin, receipt, status)
    assert not [f for f in check_balances()['findings'] if f['model'] == 'receipt'] and _gl() == {}
