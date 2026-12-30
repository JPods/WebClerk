"""Bill, 2026-12-29: "The line is drawn that journalized transactions must be reversed and cannot be canceled. Unjournalized
transations can be canceled, returning acted on items back to their original inventory and other transaction states." A receipt, a
workorder and a payment, each: act, cancel, and everything is as it was. The invoice is test_an_ended_invoice_counts_nowhere.py; what is
journalized is test_a_received_receipt_is_reversed_not_ended.py."""
import pytest

from apps.accounts.models import Ledger
from apps.core.models import Pending
from apps.core.models.pending import DEFICIT_PURPOSE
from apps.core.services.balance_checker import check_balances
from apps.core.services.delete import delete_record
from apps.core.services.door import Refused
from apps.core.services.save import save_record
from apps.core.services.verbs import run_command
from apps.products.models import InventoryLayer
from apps.transactions.models import Cash, Invoice, Purchase, PurchaseLine, Receipt, WorkOrder
from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice
from tests.test_a_received_receipt_is_reversed_not_ended import _owed, _receive, _receipt, _status
from tests.test_an_ended_invoice_counts_nowhere import _figures, _invoice, _order, _others, _refuse, buyer  # noqa: F401
from tests.test_receipt_line_stock_d10 import _stock
from tests.test_stock_count_workorder import _count, _count_wo
from tests.test_stock_layers_follow_sales import _stocked
from tests.test_what_keeps_a_document_out_of_the_gl import admin  # noqa: F401
from tests.test_workorder_build import _q, _run, _wo, cart  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures('chart_of_accounts')]


def _balanced():
    result = check_balances()
    assert result['balanced'] and not result['findings'], result['findings']


def _end(actor, document, how):
    if how == 'delete_record':
        delete_record(actor, document._meta.model_name, document.pk)
    else:
        _status(actor, document, how)


def _shelf(item):
    """(on hand, what its layers hold, what that is worth)."""
    layers = list(InventoryLayer.objects.filter(item=item))
    return _q(item), sum(float(l.remaining_qty()) for l in layers), round(sum(float(l.remaining_qty()) * float(l.unit_cost()) for l in layers), 2)


# ── a receipt ──

@pytest.mark.parametrize('how', ['canceled', 'void', 'delete', 'rejected', 'delete_record'])
def test_a_received_receipt_gives_its_goods_back(admin, how):  # noqa: F811
    """5 of 5 received at 10.00: 5 on hand, 50 owed, 0 on order. Ended: 0, 0 and 5 on order."""
    item, line, receipt = _receipt(admin)
    vendor = receipt.vendor
    assert _stock(item) == (5, 5, 0) and _owed(vendor) == 50
    _end(admin, receipt, how)
    bought = PurchaseLine.objects.get()
    assert _stock(item) == (0, 0, 5) and _shelf(item) == (0, 0, 0) and _owed(vendor) == 0 and not Ledger.objects.exists()
    assert bought.quantity['remaining'] == 5
    if how != 'delete_record':
        line.refresh_from_db()
        assert (line.quantity['active'], line.quantity['cancel'], line.quantity['staged']) == (0, 5, 5)
        assert receipt.totals['total'] == receipt.totals['balance'] == 0
    _balanced()
    run_command(admin, 'to_receipt', 'purchase', bought.purchase_id, {})        # and they are received again
    assert _stock(item) == (5, 5, 0)


def test_set_back_the_receipt_holds_its_goods_again(admin):  # noqa: F811
    item, line, receipt = _receipt(admin)
    _status(admin, receipt, 'canceled')
    _status(admin, receipt, 'released')
    assert _stock(item) == (5, 5, 0) and _shelf(item) == (5, 5, 50) and _owed(receipt.vendor) == 50
    _balanced()


def test_its_freight_is_not_owed_either(admin):  # noqa: F811
    """5 x 10.00 + 7.00 freight = 57.00 owed. Canceled: 0."""
    item, line, receipt = _receipt(admin)
    save_record(admin, {'id': receipt.pk, 'allocations': {'freight': 7}}, model_key='receipt')
    assert _owed(receipt.vendor) == 57
    _status(admin, receipt, 'canceled')
    assert _owed(receipt.vendor) == 0 and receipt.totals['balance'] == 0 and _shelf(item) == (0, 0, 0)
    _balanced()


def test_the_payment_on_a_receipt_goes_back(admin):  # noqa: F811
    """50 owed, 50 paid: 0. Canceled: the 50 is the vendor's credit, there to pay the next bill."""
    item, line, receipt = _receipt(admin)
    run_command(admin, 'add_cash', 'receipt', receipt.pk, {'amount': 50, 'method': 'check'})
    _status(admin, receipt, 'canceled')
    cash = Cash.objects.get()
    assert float(cash.available) == 50 and receipt.totals['paid'] == 0 and receipt.status == 'canceled' and _stock(item) == (0, 0, 5)
    _balanced()


@pytest.mark.parametrize('how', ['canceled', 'delete_record'])
def test_goods_that_have_left_keep_the_receipt(admin, buyer, how):  # noqa: F811
    """5 received, 3 of them sold: 2 can go back, so none do. The sale ends, and then the receipt can."""
    item, line, receipt = _receipt(admin)
    order, sold = _order(admin, buyer, quantity=3, item=item)
    invoice = _invoice(admin, order, sold, 3)
    said = _refuse(lambda: _end(admin, receipt, how), 'cannot_go_back')
    assert '5 received, 3 of them have since left' in said and 'only 2 can go back' in said and 'inventory adjustment' in said
    receipt.refresh_from_db()
    assert receipt.status != 'canceled' and _stock(item)[0] == 2 and _owed(receipt.vendor) == 50
    _status(admin, invoice, 'void')
    _end(admin, receipt, how)
    assert _shelf(item) == (0, 0, 0)
    _balanced()


def test_a_receipt_that_filled_a_shortage_stays(admin, buyer):  # noqa: F811
    """3 sold before any came: -3. 5 received: 2 on hand. Canceling the receipt would make it -3 again: refused."""
    item, line, receipt = _receipt(admin)
    _receive(admin, line, 0)
    order, sold = _order(admin, buyer, quantity=3, item=item)
    _invoice(admin, order, sold, 3)
    assert _stock(item)[0] == -3
    _receive(admin, line, 5)
    assert _stock(item)[0] == 2
    assert '3 of them have since left' in _refuse(lambda: _status(admin, receipt, 'canceled'), 'cannot_go_back')
    said = _refuse(lambda: _status(admin, Invoice.objects.get(), 'void'), 'cannot_go_back')
    assert 'made up since by goods received' in said and _stock(item)[0] == 2


def test_the_purchase_ends_after_its_receipt(admin):  # noqa: F811
    """On order 5; received; the receipt canceled: 5 on order; the purchase canceled: 0."""
    item, line, receipt = _receipt(admin)
    purchase = Purchase.objects.get()
    assert receipt.ida in _refuse(lambda: _status(admin, purchase, 'canceled'), 'receipts_first')
    _status(admin, receipt, 'canceled')
    _status(admin, purchase, 'canceled')
    assert _stock(item) == (0, 0, 0)
    _balanced()
    _status(admin, purchase, 'released')
    assert _stock(item) == (0, 0, 5)


# ── a workorder ──

@pytest.mark.parametrize('depth', [1, 0])
@pytest.mark.parametrize('how', ['canceled', 'delete_record', 'close'])
def test_a_build_is_undone(admin, cart, how, depth):  # noqa: F811
    """10 carts used 40 wheels at 8 and 10 frames at 5 (one level), or their tires and rims (the full BOM). Ended: every shelf as it was."""
    parts = [cart[name] for name in ('cart', 'wheel', 'frame', 'tire', 'rim')]
    before = [_shelf(item) for item in parts]
    assert before == [(0, 0, 0), (40, 40, 320), (20, 20, 100), (60, 60, 120), (60, 60, 180)]
    wo, line = _wo(cart['cart'], 10)
    _run('expand', wo, line_id=line.pk, depth=depth)
    _run('complete', wo)
    wo.refresh_from_db()
    assert _shelf(cart['cart'])[0] == 10 and _shelf(cart['frame']) == (10, 10, 50) and _q(cart['wheel']) == (0 if depth else 40)
    if how == 'close':
        run_command(admin, 'close', 'workorder', wo.pk, {'status': 'canceled', 'reason': 'not made'})
    else:
        _end(admin, wo, how)
    assert [_shelf(item) for item in parts] == before and _q(cart['cart'], 'on_wo') == 0
    assert not Pending.objects.filter(purpose=DEFICIT_PURPOSE, dt_processed=0).exists()
    _balanced()
    if how != 'delete_record':
        _refuse(lambda: _status(admin, wo, 'released'), 'workorder_undone')
        _refuse(lambda: run_command(admin, 'journalize', 'workorder', wo.pk, {}), 'journal_held')
        delete_record(admin, 'workorder', wo.pk)
        assert [_shelf(item) for item in parts] == before and not WorkOrder.objects.exists()


def test_carts_that_were_sold_keep_the_build(admin, buyer, cart):  # noqa: F811
    wo, line = _wo(cart['cart'], 10)
    _run('expand', wo, line_id=line.pk, depth=1)
    _run('complete', wo)
    wo.refresh_from_db()
    order, sold = _order(admin, buyer, quantity=3, item=cart['cart'])
    invoice = _invoice(admin, order, sold, 3)
    said = _refuse(lambda: _status(admin, wo, 'canceled'), 'cannot_go_back')
    assert '10 made, 3 of them have since left' in said and 'only 7 can go back' in said and _q(cart['cart']) == 7 and _q(cart['wheel']) == 0
    _status(admin, invoice, 'void')
    _status(admin, wo, 'canceled')
    assert _q(cart['cart']) == 0 and _q(cart['wheel']) == 40
    _balanced()


@pytest.mark.parametrize('how', ['canceled', 'delete_record'])
@pytest.mark.parametrize('change', [-2, 3])
def test_a_count_is_undone(admin, how, change):  # noqa: F811
    """What the book held, counted 2 short or 3 over. Ended: the book as it was, on the shelf and in the layers."""
    item, _ = _stocked()
    before = _shelf(item)
    wo = _count_wo()
    _count(wo, item, before[0] + change)
    assert _q(item) == before[0] + change
    wo.refresh_from_db()
    _end(admin, wo, how)
    assert _shelf(item) == before
    _balanced()


def test_no_work_is_done_on_a_workorder_that_ended(admin, cart):  # noqa: F811
    """A canceled build could be completed, and a canceled count could count: both moved stock."""
    wo, line = _wo(cart['cart'], 10)
    _run('expand', wo, line_id=line.pk, depth=1)
    wo.refresh_from_db()
    _status(admin, wo, 'canceled')
    _refuse(lambda: _run('complete', wo), 'workorder_ended')
    count = _count_wo()
    _status(admin, count, 'canceled')
    _refuse(lambda: _count(count, cart['wheel'], 38), 'workorder_ended')
    assert _q(cart['cart']) == 0 and _q(cart['wheel']) == 40
    _balanced()


def test_what_each_commits_is_let_go(admin, buyer, cart):  # noqa: F811
    """An order canceled by a plain save kept its 10 on on_so, and a workorder its 10 on on_wo. Set back, they are committed again."""
    order, line = _order(admin, buyer, item=cart['cart'])
    wo, _ = _wo(cart['cart'], 10)
    for document, bucket in ((order, 'on_so'), (wo, 'on_wo')):
        assert _q(cart['cart'], bucket) == 10
        _status(admin, document, 'canceled')
        assert _q(cart['cart'], bucket) == 0
        _status(admin, document, 'released')
        assert _q(cart['cart'], bucket) == 10
    _balanced()


# ── a payment ──

def _paid(admin, buyer, amount=60):  # noqa: F811
    """10 x 10.00 ordered, 4 invoiced = 40; a check for 60 pays it: 20 left on account."""
    order, line = _order(admin, buyer)
    invoice = _invoice(admin, order, line, 4)
    cash = save_record(admin, {'customer_id': buyer.pk, 'type': 'cash-in', 'amount': amount, 'method': 'check'}, model_key='cash').obj
    apply_cash_to_invoice(cash_id=cash.pk, invoice_id=invoice.pk, amount=40)
    cash.refresh_from_db()
    invoice.refresh_from_db()
    return invoice, cash


@pytest.mark.parametrize('how', ['void', 'canceled', 'delete', 'voided', 'delete_record'])
def test_a_payment_that_ends_comes_off_what_it_paid(admin, buyer, how):  # noqa: F811
    """Due 40 - 40 = 0, 20 on account, exposure 0 + 60 - 20 = 40. Ended: due 40, 0 on account, exposure 100. A void one kept its 20."""
    invoice, cash = _paid(admin, buyer)
    assert _figures(buyer) == (0, 60, 40) and float(cash.available) == 20
    _end(admin, cash, how)
    invoice.refresh_from_db()
    buyer.refresh_from_db()
    assert _figures(buyer) == (40, 60, 100) and _others(buyer) == (40, 40, 40, 460, 40, 40) and invoice.totals['balance'] == 40
    assert buyer.financial['customer']['deposits']['unapplied'] == 0 and not Ledger.objects.filter(model_name='cash').exists()
    if how != 'delete_record':
        cash.refresh_from_db()
        assert (float(cash.amount), float(cash.available), cash.status) == (60, 0, how)
        with pytest.raises((Refused, ValueError)) as refused:
            apply_cash_to_invoice(cash_id=cash.pk, invoice_id=invoice.pk, amount=40)
        assert 'worth nothing' in str(refused.value)
        _refuse(lambda: run_command(admin, 'journalize', 'cash', cash.pk, {}), 'journal_held')
    _balanced()
    if how != 'delete_record':
        _status(admin, cash, 'released')                     # the money did come: on account, for a person to apply
        assert float(cash.available) == 60 and _figures(buyer) == (40, 60, 40)
        _balanced()


def test_a_journalized_payment_does_not_end(admin, buyer):  # noqa: F811
    invoice, cash = _paid(admin, buyer)
    run_command(admin, 'journalize', 'cash', cash.pk, {})
    cash.refresh_from_db()
    for way in [lambda s=s: _status(admin, cash, s) for s in ('void', 'canceled', 'delete', 'voided')] + [lambda: delete_record(admin, 'cash', cash.pk)]:
        said = _refuse(way)
        assert 'for 60.00 is journalized' in said and 'Unapply' in said and 'unjournalize it, with a reason' in said
    assert _figures(buyer) == (0, 60, 40)


@pytest.mark.parametrize('state, says', [
    ({'gateway': 'stripe', 'status': 'complete', 'gateway_transaction_id': 'x'}, 'Refund it (Workflow, Refund card)'),
    ({'gateway': 'stripe', 'status': 'processing'}, 'Workflow, Settle charge'),
    ({'gateway': 'stripe', 'status': 'charge-unknown'}, 'Workflow, Settle charge'),
    ({'gateway': 'stripe', 'status': 'refund-unknown', 'gateway_transaction_id': 'x'}, 'Workflow, Settle refund'),
    ({'metadata': {'refunds': [{'amount_cents': 1000, 'surcharge_cents': 0}]}, 'status': 'partially-refunded'}, 'was refunded'),
    ({'reconciled': True}, 'reconciled'),
])
def test_money_a_word_cannot_undo_stays(admin, buyer, state, says):  # noqa: F811
    cash = Cash.objects.create(customer=buyer, type='cash-in', amount=60, method='card', status='released')
    Cash.objects.filter(pk=cash.pk).update(**state)
    cash.refresh_from_db()
    for way in (lambda: _status(admin, cash, 'canceled'), lambda: delete_record(admin, 'cash', cash.pk)):
        assert says in _refuse(way, 'cannot_go_back')
    assert Cash.objects.filter(pk=cash.pk).exclude(status='canceled').exists()


def test_the_balance_check_lists_a_void_payment_from_before(admin, buyer):  # noqa: F811
    """As it was: void, 20 still available and 40 applied. The way it names works."""
    invoice, cash = _paid(admin, buyer)
    Cash.objects.filter(pk=cash.pk).update(status='void')
    [found] = [f for f in check_balances()['findings'] if f['check'] == 'document.ended_but_counted']
    assert (found['model'], found['record_id'], found['have']) == ('cash', cash.pk, 60) and '40.00 applied' in found['message']
    cash.refresh_from_db()
    _status(admin, cash, 'planned')
    _status(admin, cash, 'void')
    assert _figures(buyer) == (40, 60, 100)
    _balanced()


def test_no_receipt_left_behind(admin):  # noqa: F811
    """A receipt line deleted with its receipt leaves no layer holding goods, and no ledger row."""
    item, line, receipt = _receipt(admin)
    delete_record(admin, 'receipt', receipt.pk)
    assert not Receipt.objects.exists() and not Ledger.objects.exists() and _shelf(item) == (0, 0, 0)
