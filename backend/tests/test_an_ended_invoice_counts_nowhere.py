"""Bill, Q849 (2026-12-29): "yes, a journalized invoice cannot be voided, canceled, or deleted." One that is not journalized may
be, and from then on it counts nowhere: not in what is due, not in its aging or the credit left, and its order has its quantity
back. It still counted since 29fe75d9 (2026-09-17)."""
import time
from collections import defaultdict
from datetime import timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from django.utils import timezone

from apps.accounts.models import GlJournal, Ledger
from apps.accounts.services import collections_dashboard
from apps.accounts.services.aged_receivables import aged_receivables_report, customer_statement
from apps.accounts.services.cash_conversion import get_cash_conversion
from apps.accounts.services.finance_charges import finance_charges_due
from apps.accounts.services.period_close import aging_at
from apps.core.models import Log, Pending, Setting
from apps.core.models.pending import DEFICIT_PURPOSE
from apps.core.services.balance_checker import check_balances
from apps.core.services.dashboard.dashboard_commerce import get_sales_dashboard
from apps.core.services.delete import delete_record
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.core.services.verbs import run_command
from apps.orgs.models import Customer
from apps.orgs.services.org_metrics import compute_org_metrics
from apps.products.models import Item
from apps.transactions.models import Cash, Invoice, InvoiceLine, Order, OrderLine
from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice
from apps.transactions.services.validate_credit import check_credit_limit
from tests.test_statement_prints import receivables_settings  # noqa: F401  (autouse)
from tests.test_stock_layers_follow_sales import _stocked
from tests.test_what_keeps_a_document_out_of_the_gl import admin  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures('chart_of_accounts')]
ENDS = ('void', 'canceled', 'delete', ' Void ', 'rejected', 'cancelled', 'voided', 'declined', 'deleted')


@pytest.fixture
def buyer(db):
    return Customer.objects.create(company='Ann', financial={'customer': {'credit': {'limit': 500}}})


def _order(admin, buyer, quantity=10, unit=10, item=None, **more):  # noqa: F811
    """10 at 10.00 = 100.00, no tax."""
    order = Order.objects.create(customer=buyer, terms='N30', status='released', finance={'sales_tax_rate': 0}, **more)
    item = item or Item.objects.create(name='Bench', flags={'not_tracked': True})
    line = OrderLine.objects.create(order=order, item={'item_id': item.pk, 'id_num': item.pk}, price={'unit': unit},
                                    quantity={'active': quantity, 'staged': quantity})
    run_command(admin, 'recalc', 'order', order.pk, {})
    Order.objects.filter(pk=order.pk).update(status='released')
    return order, line


def _invoice(admin, order, line, quantity):  # noqa: F811
    known = set(Invoice.objects.values_list('pk', flat=True))
    run_command(admin, 'to_invoice', 'order', order.pk, {'lines': [{'line_id': line.pk, 'qty': quantity}]})
    return Invoice.objects.exclude(pk__in=known).get()


def _figures(buyer):
    """What is stored on the customer, as the save left it: due, left to invoice, exposure."""
    buyer.refresh_from_db()
    held = buyer.financial['customer']['balances']
    return held['due'], held['open_orders'], held['total_exposure']


def _others(buyer):
    """receivable, its ledger, net balance, credit left, credit used, the aging together."""
    buyer.refresh_from_db()
    fin, cust = buyer.financial, buyer.financial['customer']
    aging = cust['balances']['current'] + sum(cust['aging'][k] for k in ('period_1', 'period_2', 'period_3'))
    return (fin['summary']['receivable'], fin['summary']['receivable_ledger'], fin['common']['net_balance'],
            cust['credit']['available'], cust['credit']['used'], aging)


def _status(actor, document, status, **more):
    save_record(actor, {'id': document.pk, 'status': status, **more}, model_key=document._meta.model_name)
    document.refresh_from_db()


def _gl():
    net = defaultdict(float)
    for row in GlJournal.objects.all():
        net[row.account] += float(row.debit or 0) - float(row.credit or 0)
    return {account: round(value, 2) for account, value in net.items() if round(value, 2)}


def _refuse(act, code='must_be_reversed'):
    with pytest.raises(Refused) as refused:
        act()
    assert (refused.value.status, refused.value.code) == (409, code)
    return refused.value.message


# ── one not journalized ends, and counts nowhere ──

@pytest.mark.parametrize('status', ENDS)
def test_ending_it_gives_the_order_its_quantity_back(admin, buyer, status):  # noqa: F811
    """Order 10 x 10.00 = 100. Invoice 4: due 40, left 100 - 100 x 4/10 = 60, exposure 100. Ended: 0 + 100 = 100."""
    order, line = _order(admin, buyer)
    invoice = _invoice(admin, order, line, 4)
    assert _figures(buyer) == (40, 60, 100) and _others(buyer) == (40, 40, 40, 460, 40, 40)
    _status(admin, invoice, status)
    line.refresh_from_db()
    assert invoice.status == status or status == ' Void '
    assert _figures(buyer) == (0, 100, 100) and _others(buyer) == (0, 0, 0, 500, 0, 0)
    assert line.quantity['remaining'] == 10 and not Ledger.objects.filter(model_name='invoice').exists()
    assert invoice.totals['total'] == invoice.totals['balance'] == 0
    held = invoice.lines.get()                               # it still says what it was
    assert (held.quantity['active'], held.quantity['cancel'], held.quantity['staged'], held.price['unit']) == (0, 4, 4, 10)
    report = aged_receivables_report()['customers']
    assert not report or (report[0]['balance_due'], report[0]['open_orders']) == (0, 100)
    result = check_balances()
    assert result['balanced'] and not result['findings'], result['findings']


def test_deleting_it_does_the_same(admin, buyer):  # noqa: F811
    order, line = _order(admin, buyer)
    delete_record(admin, 'invoice', _invoice(admin, order, line, 4).pk)
    assert _figures(buyer) == (0, 100, 100) and _others(buyer) == (0, 0, 0, 500, 0, 0)


def test_the_credit_check_owes_nothing_once_the_order_is_finished(admin, buyer):  # noqa: F811
    """All 10 invoiced, 100 due; void: 0 due, 100 left; the order is canceled: 0 and 0. It stayed at 100."""
    order, line = _order(admin, buyer)
    invoice = _invoice(admin, order, line, 10)
    assert _figures(buyer) == (100, 0, 100)
    _status(admin, invoice, 'void')
    assert _figures(buyer) == (0, 100, 100)
    run_command(admin, 'close', 'order', order.pk, {'status': 'canceled', 'reason': 'not wanted'})
    credit = check_credit_limit(buyer.pk, new_amount=25)
    assert (credit['balance_due'], credit['open_orders'], credit['total_exposure']) == (0, 0, 25)


def test_the_order_is_invoiced_again_and_the_goods_leave_once(admin, buyer):  # noqa: F811
    """7 on the shelf. Invoice 4: 3 left. Void: 7. Invoice 4 again: 3, and 40 due."""
    item, _ = _stocked(layers=((7, 5),))
    shelf = lambda: Item.objects.get(pk=item.pk).quantity['on_hand']  # noqa: E731
    order, line = _order(admin, buyer, item=item)
    first = _invoice(admin, order, line, 4)
    assert shelf() == 3
    _status(admin, first, 'void')
    assert shelf() == 7
    _invoice(admin, order, line, 4)
    assert shelf() == 3 and _figures(buyer) == (40, 60, 100) and check_balances()['balanced']
    delete_record(admin, 'invoice', first.pk)                # the void one goes, and gives nothing back twice
    assert shelf() == 3 and _figures(buyer) == (40, 60, 100)


def test_every_sum_of_unpaid_invoices_leaves_the_void_one_out(admin, buyer):  # noqa: F811
    """10 x 10.00 ordered; 4 invoiced = 40 and 3 invoiced = 30: 70 unpaid, on two invoices. The 30 is voided: 40, on one, and its
    own balance is 0. No figure is told which one is void."""
    order, line = _order(admin, buyer)
    kept, ended = _invoice(admin, order, line, 4), _invoice(admin, order, line, 3)
    company = Setting.objects.get(purpose='wc:company_profile')
    company.config['receivables'] = {'default_term': 'N30', 'finance_charge_pct': 1.5, 'finance_charge_term': 'DOR',
                                     'finance_charge_minimum': 0.01, 'finance_charge_grace_days': 35}
    company.save()

    def sums():
        buyer.refresh_from_db()
        today, report = timezone.now().date().isoformat(), aged_receivables_report()['customers']
        health = collections_dashboard.get_customer_health(buyer.pk)
        cash_stage = next(s for s in get_cash_conversion()['stages'] if s['name'] == 'invoice_to_cash')
        sold = compute_org_metrics(buyer)['periods']['lifetime']
        return {
            'the balances of the invoices': sum(i.totals['balance'] for i in Invoice.objects.filter(customer=buyer)),
            'the ledger': float(sum(r.value_available for r in Ledger.objects.filter(org_id=buyer.pk))),
            'receivable': buyer.financial['summary']['receivable'],
            'due': buyer.financial['customer']['balances']['due'],
            'credit used': buyer.financial['customer']['credit']['used'],
            'aged receivables': report[0]['balance_due'],
            'the statement': customer_statement(buyer.pk)['statement']['balance_due'],
            'the period close': aging_at('AR', today, int(time.time() * 1000) + 1000)['totals']['total'],
            'collections': health['open_invoices']['total'],
            'all collections': collections_dashboard._get_dso_current()['total_ar'],
            'invoice to cash': cash_stage['value_stalled'],
            'the credit check': check_credit_limit(buyer.pk)['balance_due'],
            'the finance charge': finance_charges_due(timezone.now().date() + timedelta(days=200))['charged'][0]['past_due'],
            'sold': sold['amount'],
            'the sales dashboard': get_sales_dashboard({})['transactions']['invoices']['total'],
        }, health['open_invoices']['count'], cash_stage['count_in_stage'], sold['count']
    before, *counts = sums()
    assert set(before.values()) == {70} and counts == [2, 2, 2], before
    _status(admin, ended, 'void')
    after, *counts = sums()
    assert set(after.values()) == {40} and counts == [1, 1, 1], after
    kept.refresh_from_db()
    assert (ended.totals['balance'], ended.totals['total'], ended.totals['amount']) == (0, 0, 0) and kept.totals['balance'] == 40
    assert _figures(buyer) == (40, 60, 100)


def test_its_shipping_is_not_owed_either(admin, buyer):  # noqa: F811
    """4 x 10.00 + 7.00 on the document + 3.00 on the line = 50.00."""
    order, line = _order(admin, buyer)
    invoice = _invoice(admin, order, line, 4)
    save_record(admin, {'id': invoice.pk, 'allocations': {'shipping': 7}, 'lines': [
        {'id': invoice.lines.get().pk, '_dirty': True, 'cost': {'shipping': 3}}]}, model_key='invoice')
    assert _figures(buyer)[0] == 50
    _status(admin, invoice, 'void')
    assert _figures(buyer) == (0, 100, 100) and invoice.lines.get().totals['total'] == 0


def test_set_back_it_stands_again_as_it_was(admin, buyer):  # noqa: F811
    order, line = _order(admin, buyer)
    invoice = _invoice(admin, order, line, 4)
    _status(admin, invoice, 'void')
    _status(admin, invoice, 'canceled')                      # from one ended word to another moves nothing
    _status(admin, invoice, 'released')
    held = invoice.lines.get()
    assert held.quantity['active'] == 4 and 'cancel' not in held.quantity
    assert _figures(buyer) == (40, 60, 100) and check_balances()['balanced']


@pytest.mark.parametrize('mark', [{'_dirty': True}, {'_dirty': False}, {}, {'_delete': True}])
def test_what_the_payload_says_of_its_lines_changes_nothing(admin, buyer, mark):  # noqa: F811
    order, line = _order(admin, buyer)
    invoice = _invoice(admin, order, line, 4)
    _status(admin, invoice, 'void', lines=[{'id': invoice.lines.get().pk, **mark, 'quantity': {'active': 7}}],
            _totals_preview={'total': 70})
    assert _figures(buyer) == (0, 100, 100)


def test_an_ended_invoice_takes_no_more_lines(admin, buyer):  # noqa: F811
    order, line = _order(admin, buyer)
    invoice = _invoice(admin, order, line, 4)
    _status(admin, invoice, 'void')
    for lines in ([{'id': invoice.lines.get().pk, '_dirty': True, 'quantity': {'active': 2}}],
                  [{'item': {'description': 'more'}, 'quantity': {'active': 1}, 'price': {'unit': 5}}]):
        _refuse(lambda: save_record(admin, {'id': invoice.pk, 'lines': lines}, model_key='invoice'), 'invoice_ended')  # noqa: B023
    save_record(admin, {'id': invoice.pk, 'purpose': 'looked at'}, model_key='invoice')
    assert _figures(buyer) == (0, 100, 100)


def test_one_locked_by_hand_after_it_ended_stays_ended(admin, buyer):  # noqa: F811
    order, line = _order(admin, buyer)
    invoice = _invoice(admin, order, line, 4)
    _status(admin, invoice, 'void')
    run_command(admin, 'lock', 'invoice', invoice.pk, {'reason': 'audit'})
    assert _figures(buyer) == (0, 100, 100)
    run_command(admin, 'unlock', 'invoice', invoice.pk, {'reason': 'done'})
    invoice.refresh_from_db()
    assert invoice.status == 'void' and invoice.lines.get().quantity['cancel'] == 4 and _figures(buyer) == (0, 100, 100)


def test_a_save_that_goes_round_the_door_ends_it_too(admin, buyer):  # noqa: F811
    order, line = _order(admin, buyer)
    invoice = Invoice.objects.get(pk=_invoice(admin, order, line, 4).pk)
    invoice.status = 'canceled'
    invoice.save(update_fields=['status'])
    invoice.refresh_from_db()
    assert _figures(buyer) == (0, 100, 100) and invoice.totals['balance'] == 0


# ── the money on it goes back to its payment ──

@pytest.mark.parametrize('end', ['void', 'delete_record'])
def test_the_payment_on_it_goes_back_to_the_customers_account(admin, buyer, end):  # noqa: F811
    """40 due, 15 paid: 25 due. Ended: 0 due, 15 on account, net 0 - 15 = -15, exposure 0 + 100 - 15 = 85. The payment stays."""
    order, line = _order(admin, buyer)
    invoice = _invoice(admin, order, line, 4)
    run_command(admin, 'add_cash', 'invoice', invoice.pk, {'amount': 15, 'method': 'check'})
    cash = Cash.objects.get()
    assert _figures(buyer) == (25, 60, 85) and cash.available == 0
    if end == 'void':
        _status(admin, invoice, 'void')
        assert invoice.totals['balance'] == invoice.totals['received'] == 0 and invoice.status == 'void'
    else:
        delete_record(admin, 'invoice', invoice.pk)
    cash.refresh_from_db()
    buyer.refresh_from_db()
    assert (float(cash.amount), float(cash.available), cash.customer_id) == (15, 15, buyer.pk)
    assert buyer.financial['customer']['deposits']['unapplied'] == 15 and buyer.financial['summary']['net'] == -15
    assert _figures(buyer) == (0, 100, 85)
    assert [(r.model_name, float(r.value_available)) for r in Ledger.objects.filter(org_id=buyer.pk)] == [('cash', -15)]
    result = check_balances()
    assert result['balanced'] and not result['findings'], result['findings']
    again = _invoice(admin, order, line, 4)                  # and it pays the next one
    apply_cash_to_invoice(cash_id=cash.pk, invoice_id=again.pk, amount=15)
    assert _figures(buyer) == (25, 60, 85)


def test_a_write_off_is_no_payment_and_is_canceled_first(admin, buyer):  # noqa: F811
    order, line = _order(admin, buyer)
    invoice = _invoice(admin, order, line, 4)
    run_command(admin, 'add_cash', 'invoice', invoice.pk, {'amount': 5, 'method': 'write-off', 'reason': 'goodwill'})
    said = _refuse(lambda: _status(admin, invoice, 'void'), 'cannot_go_back')
    assert '5.00' in said and 'nothing was changed' in said and _figures(buyer) == (35, 60, 95)


def test_goods_short_when_sold_go_back(admin, buyer):  # noqa: F811
    """7 on the shelf, 9 invoiced: -2. Void: 7, and no shortage open."""
    item, _ = _stocked(layers=((7, 5),))
    order, line = _order(admin, buyer, item=item)
    invoice = _invoice(admin, order, line, 9)
    assert Item.objects.get(pk=item.pk).quantity['on_hand'] == -2
    _status(admin, invoice, 'void')
    assert Item.objects.get(pk=item.pk).quantity['on_hand'] == 7
    assert check_balances()['balanced'] and not Pending.objects.filter(purpose=DEFICIT_PURPOSE, dt_processed=0).exists()


def test_an_order_with_an_invoice_is_not_canceled_by_a_save_either(admin, buyer):  # noqa: F811
    """order~close refused it (Bill, 2026-11-30) and a plain save of the status did not. The invoice ends first: then 0 to invoice."""
    order, line = _order(admin, buyer)
    invoice = _invoice(admin, order, line, 4)
    assert 'Void each invoice first' in _refuse(lambda: _status(admin, order, 'canceled'), 'order_has_invoices')
    _status(admin, invoice, 'void')
    _status(admin, order, 'canceled')
    assert _figures(buyer) == (0, 0, 0)
    _status(admin, order, 'released')
    line.refresh_from_db()
    assert line.quantity['remaining'] == 10 and _figures(buyer) == (0, 100, 100)


# ── one journalized does not end ──

def _posted(admin, buyer, **more):  # noqa: F811
    order, line = _order(admin, buyer, **more)
    invoice = _invoice(admin, order, line, 4)
    run_command(admin, 'journalize', 'invoice', invoice.pk, {})
    invoice.refresh_from_db()
    assert invoice.dt_journaled
    return order, line, invoice


def test_a_journalized_invoice_does_not_end_by_any_door(admin, buyer):  # noqa: F811
    order, line, invoice = _posted(admin, buyer)
    held = invoice.lines.get()

    def raw():
        again = Invoice.objects.get(pk=invoice.pk)
        again.status = 'void'
        again.save(update_fields=['status'])
    ways = [lambda s=s: _status(admin, invoice, s) for s in ENDS]
    ways += [lambda m=m: _status(admin, invoice, 'void', lines=[{'id': held.pk, 'quantity': {'active': 4}, **m}])
             for m in ({'_dirty': False}, {'_dirty': True}, {'_dirty': 'false'}, {})]
    ways += [lambda: _status(Actor.system(), invoice, 'void'), raw,
             lambda: delete_record(admin, 'invoice', invoice.pk), lambda: Invoice.objects.filter(pk=invoice.pk).delete(),
             lambda: Invoice.objects.get(pk=invoice.pk).delete(),
             lambda: _status(admin, invoice, invoice.status, is_active=False),
             lambda: _status(admin, invoice, invoice.status, lines=[{'id': held.pk, '_dirty': True, 'parent_line_id': line.pk + 99}])]
    for parent in ({'parent_model': '', 'parent_id': None}, {'parent_id': order.pk + 99}):  # the door keeps its order: nothing moves
        _status(admin, invoice, invoice.status, **parent)
    for way in ways:
        said = _refuse(way)
        assert 'credit memo' in said and 'unjournalize it, with a reason' in said and 'unapply' not in said
    invoice.refresh_from_db()
    held.refresh_from_db()
    assert (invoice.status, invoice.is_active, invoice.parent_id, held.parent_line_id) == ('released', True, order.pk, line.pk)
    assert _figures(buyer) == (40, 60, 100)
    tried = Log.objects.filter(purpose='refused-edit', model_name='invoice', record_id=invoice.pk)
    assert tried.exists() and tried.first().config['details']['code'] == 'must_be_reversed'
    for status in ('complete', 'closed', 'archived'):        # finished is not undone
        _status(admin, invoice, status)
        assert invoice.status == status and _figures(buyer)[0] == 40


def test_the_admin_page_refuses_it_too(admin, buyer, client):  # noqa: F811
    order, line, invoice = _posted(admin, buyer)
    client.force_login(admin.user)
    client.post('/admin/transactions/invoice/', {'action': 'delete_selected', '_selected_action': [invoice.pk], 'post': 'yes'})
    assert Invoice.objects.filter(pk=invoice.pk).exists() and _figures(buyer) == (40, 60, 100)


def test_a_credit_memo_reverses_it(admin, buyer):  # noqa: F811
    """Invoice 4 of 10: due 40, left 60. A memo of -4: due 40 - 40 = 0, remaining 10 - (4 - 4) = 10, left 100."""
    order, line, invoice = _posted(admin, buyer)
    assert _gl()
    memo = save_record(admin, {'customer_id': buyer.pk, 'terms': 'N30', 'parent_model': 'order', 'parent_id': order.pk,
                               'finance': {'sales_tax_rate': 0}, 'lines': [
                                   {'item': {'item_id': line.item['item_id']}, 'quantity': {'active': -4}, 'price': {'unit': 10},
                                    'refs': {'source': {'order_line_id': line.pk}}}]}, model_key='invoice').obj
    run_command(admin, 'journalize', 'invoice', memo.pk, {})
    assert _figures(buyer) == (0, 100, 100) and _others(buyer)[:3] == (0, 0, 0) and _gl() == {}
    run_command(admin, 'transfer_credit', 'invoice', memo.pk, {'invoice_id': invoice.pk, 'amount': 40, 'reason': 'reversed'})
    for document in (invoice, memo):
        document.refresh_from_db()
        assert document.totals['balance'] == 0
    assert _figures(buyer) == (0, 100, 100) and _gl() == {} and check_balances()['balanced']


def test_unjournalized_it_may_end(admin, buyer):  # noqa: F811
    """The other way the refusal names: 40 due, 40 paid, posted. Void: 0 due, the 40 on account, 0 + 100 - 40 = 60."""
    order, line, invoice = _posted(admin, buyer)
    run_command(admin, 'add_cash', 'invoice', invoice.pk, {'amount': 40, 'method': 'check'})
    _refuse(lambda: _status(admin, invoice, 'void'))
    run_command(admin, 'unjournalize', 'invoice', invoice.pk, {'reason': 'billed by mistake'})
    invoice.refresh_from_db()
    _status(admin, invoice, 'void')
    assert _figures(buyer) == (0, 100, 60) and _gl() == {} and _others(buyer)[:3] == (0, 0, -40)
    result = check_balances()
    assert result['balanced'] and not result['findings'], result['findings']


@pytest.mark.parametrize('status', ENDS)
def test_an_ended_invoice_is_not_journalized(admin, buyer, status):  # noqa: F811
    order, line = _order(admin, buyer)
    invoice = _invoice(admin, order, line, 4)
    _status(admin, invoice, status)
    _refuse(lambda: run_command(admin, 'journalize', 'invoice', invoice.pk, {}), 'journal_held')
    assert _gl() == {}


# ── what ended before the rule ──

def test_the_balance_check_lists_what_ended_before_and_what_it_says_works(admin, buyer):  # noqa: F811
    """Journalized and void: 40 stands. Not journalized and void: 40 due, 4 of the order taken."""
    _, _, posted = _posted(admin, buyer)
    order, line = _order(admin, buyer)
    loose = _invoice(admin, order, line, 4)
    assert _figures(buyer) == (80, 120, 200)
    Invoice.objects.filter(pk__in=(posted.pk, loose.pk)).update(status='void')            # as before the rule
    result = check_balances()
    found = {(f['check'], f['record_id']): f for f in result['findings']}
    assert set(found) == {('document.ended_but_standing', posted.pk), ('document.ended_but_counted', loose.pk)}
    assert not result['balanced']                            # 40 that nobody owes
    said = found['document.ended_but_standing', posted.pk]['message']
    assert '40.00' in said and 'credit memo' in said and 'back to released' in said
    counted = found['document.ended_but_counted', loose.pk]
    assert '40.00' in counted['message'] and 'planned' in counted['message'] and (counted['have'], counted['expect']) == (40, 0)
    _status(admin, loose, 'planned')
    _status(admin, loose, 'void')
    _status(admin, posted, 'released')
    assert _figures(buyer) == (40, 160, 200) and not check_balances()['findings']


def test_the_ledger_is_its_documents_and_a_row_without_one_goes(admin, buyer):  # noqa: F811
    """Bill, 2026-12-29: "ledgers for a customer should exactly match that customer's unapplied payments and unpaid invoices." 40 owed and
    15 on account; a row of 30 for an invoice that is gone; the row of the 40 on nobody."""
    order, line = _order(admin, buyer)
    invoice = _invoice(admin, order, line, 4)
    save_record(admin, {'customer_id': buyer.pk, 'type': 'cash-in', 'amount': 15, 'method': 'check'}, model_key='cash')
    assert sorted(float(r.value_available) for r in Ledger.objects.filter(org_id=buyer.pk)) == [-15, 40]
    assert not check_balances()['findings']
    stray = Ledger.objects.create(model_name='invoice', source='AR', parent_id=invoice.pk + 999, org_id=buyer.pk, value_available=30)
    Ledger.objects.filter(model_name='cash').update(value_available=-10)
    found = {(f['check'], f['record_id']): f for f in check_balances()['findings']}
    assert float(found['ledger.no_record', stray.pk]['have']) == 30
    said = [f['message'] for f in check_balances()['findings'] if f['check'] == 'ledger.account']
    assert len(said) == 2 and 'holds 70.00 for invoice' in said[0] and '40.00' in said[0] and 'holds -10.00 for cash' in said[1] and '-15.00' in said[1]
    call_command('rebuild_invoice_ledgers', stdout=StringIO())
    assert not Ledger.objects.filter(pk=stray.pk).exists() and Ledger.objects.filter(model_name='invoice').count() == 1
