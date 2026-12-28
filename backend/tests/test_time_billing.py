"""Approved hours become invoice lines, once (Bill, 2026-12-21, revision 6; Q473, Q479, Q496)."""
import datetime as dt
from decimal import Decimal

import pytest

from apps.core.models import Action
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.core.services.verbs import run_command
from apps.transactions.models import Invoice, Order, TimeEntry
from apps.transactions.services import time_entry
from tests.test_time_entry import (MONDAY, _approve, _clock, _entry, _item, _ms, _person, _sheet,  # noqa: F401
                                   new_york, steve, task)

pytestmark = pytest.mark.django_db
HOUR = 3600000


@pytest.fixture
def hours_order(steve):
    """40 hours of a time item, at 150 and costing 60, on an order."""
    from apps.orgs.models import OrgBase
    from apps.products.models import Item
    me = Actor(user=steve)
    item = Item.objects.get(pk=save_record(me, {
        'model_name': 'item', 'ida': 'SVC-CREEK', 'sku': 'SVC-CREEK', 'name': 'Creek survey', 'kind': 'service',
        'purpose': 'time-tracking', 'uom': 'HR', 'price': {'base': 150}, 'cost': {'standard': 60},
        'flags': {'not_tracked': True}}).obj_id)
    buyer = OrgBase.objects.create(company='Time Buyer', org_type='customer', is_active=True)
    return Order.objects.get(pk=save_record(me, {
        'model_name': 'order', 'customer_id': buyer.pk, 'terms': 'N30', 'attention': 'Pat', 'lines': [{
            '_dirty': True, 'item_fk_id': item.pk, 'item': {'id': item.pk, 'item_id': item.pk, 'description': 'Creek'},
            'quantity': {'active': 40}, 'price': {'unit': 150}, 'cost': {'unit': 60}}]}).obj_id)


def _week_on(person, order_line, days, week=0):
    """A week sheet with one line on the order line, and typed hours on the days given."""
    sheet = _sheet(person, [{'order_line': order_line.pk}], moment=_ms(MONDAY + dt.timedelta(days=7 * week), 12))
    line = sheet.config['lines'][0]
    for day, hours in enumerate(days):
        if hours:
            _entry(person, sheet, {**line}, day + 7 * week, hours)
    return sheet


def _apply(order):
    """What My Week's Apply does: approved hours meant for the order go onto it (Bill, 2026-12-23)."""
    from apps.transactions.services.time_billing import _for_order, apply_to_order
    ready = list(_for_order(order).filter(order_line__order_id=order.pk).select_related('item', 'order_line'))
    if ready:
        apply_to_order(ready, order)


def _invoice(person, order, apply=True, **body):
    if apply:
        _apply(order)
    made = run_command(Actor(user=person), 'to_invoice', 'order', order.pk, body)
    return Invoice.objects.get(pk=made['invoice_id']), made['messages']


def _refused(code, fn, *a, **k):
    with pytest.raises(Refused) as refused:
        fn(*a, **k)
    assert refused.value.code == code, refused.value
    return refused.value


# ── an order's hours ──────────────────────────────────────────────────────────

def test_hours_nobody_tracks_are_invoiced_whole_and_said(steve, hours_order):
    """A time item holds no stock, so the order's hours go; cut down, the rest stays on the order."""
    line = hours_order.lines.get()
    invoice, messages = _invoice(steve, hours_order)
    billed = invoice.lines.get()
    assert billed.quantity['active'] == 40 and 'no time is recorded' in messages[0]
    save_record(Actor(user=steve), {'model_name': 'invoice', 'id': invoice.pk,
                                    'lines': [{'_dirty': True, 'id': billed.pk, 'quantity': {'active': 7.5}}]})
    billed.refresh_from_db(); line.refresh_from_db()
    assert (billed.totals['amount'], billed.totals['cost'], billed.totals['margin']) == (1125.0, 450.0, 675.0)
    assert line.quantity['remaining'] == 32.5


def test_an_order_bills_its_approved_hours_once_and_its_remaining_falls(steve, hours_order):
    line = hours_order.lines.get()
    sheet = _week_on(steve, line, [6, 1.5])
    refused = _refused('nothing_approved', _invoice, steve, hours_order)    # worked, and nobody has approved it
    assert '7.5 hours are not approved yet' in refused.message
    _approve(steve, sheet)
    invoice, messages = _invoice(steve, hours_order)
    billed = invoice.lines.get()
    assert (billed.quantity['active'], billed.totals['amount'], billed.totals['cost']) == (7.5, 1125.0, 450.0)
    assert '7.5 approved hours invoiced' in messages[0]
    invoice.refresh_from_db()                                                # and stays on the invoice (fix 2)
    kept = [c['mgs'] for c in invoice.comments['process'] if c.get('source') == 'to_invoice']
    assert kept and '7.5 approved hours invoiced' in kept[0] and hours_order.ida in kept[0]
    assert set(TimeEntry.objects.values_list('status', 'invoice_line_id')) == {('billed', billed.pk)}
    line.refresh_from_db()
    assert line.quantity['remaining'] == 32.5                                # Q473
    _refused('nothing_approved', _invoice, steve, hours_order)               # the same week is not billed twice
    _approve(steve, _week_on(steve, line, [2], week=1))                      # next week bills only its own
    assert _invoice(steve, hours_order)[0].lines.get().quantity['active'] == 2
    from apps.core.services.delete import delete_record
    delete_record(Actor(user=steve), 'invoice', invoice.pk)                  # deleting opens its hours again
    assert sorted(TimeEntry.objects.values_list('hours', 'status')) == [            # applied to the order still
        (Decimal('1.50'), 'applied'), (Decimal('2.00'), 'billed'), (Decimal('6.00'), 'applied')]
    assert all(TimeEntry.objects.values_list('dt_approved', flat=True))      # approval stands
    assert _invoice(steve, hours_order)[0].lines.get().quantity['active'] == 7.5


def _raised_notes(line):
    return [[c['mgs'] for c in (line.comments or {}).get(channel) or [] if c.get('source') == 'time_billing']
            for channel in ('process', 'public')]


def test_an_overship_raises_the_order_and_says_so(steve, hours_order):
    """Q505, Q531: every approved hour is billed; applying hours past the line raises it to them, with
    the overship notes, so To Invoice bills them all and raises nothing more."""
    line = hours_order.lines.get()
    _approve(steve, _week_on(steve, line, [10, 10, 10, 8, 6]))
    invoice, messages = _invoice(steve, hours_order)
    assert invoice.lines.get().quantity['active'] == 44
    assert 'raised' not in messages[0]
    assert set(TimeEntry.objects.values_list('status', flat=True)) == {'billed'}
    line.refresh_from_db()
    assert (line.quantity['active'], line.quantity['remaining']) == (44, 0)
    process, public = _raised_notes(line)
    assert len(process) == 1 and 'from 40 to 44' in process[0] and 'Q531' in process[0]
    assert len(public) == 1 and 'from 40 to 44' in public[0]


def _overshipped(steve, hours_order):
    """To Invoice still raises when the line was billed without hours first: all 40 billed, then 4
    applied hours (under the 40 ordered, so applying raises nothing) pass what is left (Q505)."""
    line = hours_order.lines.get()
    _invoice(steve, hours_order)                                             # nothing tracked: all 40 billed
    _approve(steve, _week_on(steve, line, [4]))
    invoice, messages = _invoice(steve, hours_order)
    assert 'raised from 40 to 44' in messages[0]
    return line, invoice, invoice.lines.get()


def _undone(line):
    return [e['mgs'] for e in line.comments.get('process', []) if e.get('key', '').endswith('-undone')]


def test_a_released_line_undoes_its_raise_once(steve, hours_order):
    """Q515: set to 0, the line lets its hours go and the order line drops back by its raise (4)."""
    line, invoice, billed = _overshipped(steve, hours_order)
    for _again in range(2):
        save_record(Actor(user=steve), {'model_name': 'invoice', 'id': invoice.pk,
                                        'lines': [{'_dirty': True, 'id': billed.pk, 'quantity': {'active': 0}}]})
    line.refresh_from_db()
    assert (line.quantity['active'], line.quantity['remaining']) == (40, 0)
    assert len(_undone(line)) == 1 and 'from 44 to 40' in _undone(line)[0] and str(invoice.ida) in _undone(line)[0]
    assert set(TimeEntry.objects.values_list('status', flat=True)) == {'applied'}   # back on the order, unbilled


def test_a_deleted_line_undoes_its_raise(steve, hours_order):
    line, invoice, billed = _overshipped(steve, hours_order)
    save_record(Actor(user=steve), {'model_name': 'invoice', 'id': invoice.pk,
                                    'lines': [{'_delete': True, 'id': billed.pk}]})
    line.refresh_from_db()
    assert (line.quantity['active'], line.quantity['remaining']) == (40, 0)
    assert len(_undone(line)) == 1


def test_a_line_that_raised_nothing_changes_no_order(steve, hours_order):
    line = hours_order.lines.get()
    _approve(steve, _week_on(steve, line, [4]))
    invoice, _messages = _invoice(steve, hours_order)
    save_record(Actor(user=steve), {'model_name': 'invoice', 'id': invoice.pk,
                                    'lines': [{'_dirty': True, 'id': invoice.lines.get().pk, 'quantity': {'active': 0}}]})
    line.refresh_from_db()
    assert line.quantity['active'] == 40 and not _undone(line)


def test_to_invoice_marks_exactly_the_entries_it_billed(steve, hours_order):
    """fill's entries go to mark: an entry approved between them is not billed by the line."""
    line = hours_order.lines.get()
    sheet = _week_on(steve, line, [3, 2])
    first, second = TimeEntry.objects.order_by('dt_begin')
    _approve(steve, sheet, entries=[first.pk])
    from apps.transactions.services import time_billing
    real_mark = time_billing.mark

    def approve_then_mark(invoice, chosen):
        _approve(steve, sheet, entries=[second.pk])                          # approved while the invoice was saved
        return real_mark(invoice, chosen)
    time_billing.mark = approve_then_mark
    try:
        invoice, _messages = _invoice(steve, hours_order)
    finally:
        time_billing.mark = real_mark
    assert invoice.lines.get().quantity['active'] == 3
    assert list(TimeEntry.objects.order_by('dt_begin').values_list('status', flat=True)) == ['billed', 'open']


def test_clock_hours_are_rounded_when_billed(steve, hours_order, monkeypatch):
    line = hours_order.lines.get()
    action = Action.objects.create(action={'en': 'Creek walk'}, config={'billable': {
        'record_id': hours_order.pk, 'order_line': line.pk, 'customer_id': hours_order.customer_id}})
    span = run_command(Actor(user=steve), 'clock_change', 'action', action.pk,
                       {'dt_in': _ms(MONDAY, 9), 'dt_out': _ms(MONDAY, 9) + 70 * 60000})['span_id']   # 1h 10m
    piece = TimeEntry.objects.get(pk=span)
    assert (piece.order_line_id, piece.hours) == (line.pk, Decimal('1.17'))
    assert time_entry.billed_hours(piece) == Decimal('1.25')
    sheet = _week_on(steve, line, [2])
    _approve(steve, sheet)
    invoice, messages = _invoice(steve, hours_order)
    assert invoice.lines.get().quantity['active'] == 3.25
    assert '2026-12-14: 2 typed and 1.17 clocked' in messages[0]             # Q496: the days that hold both
    monkeypatch.setattr(time_entry, 'time_rules', lambda: {'round_minutes': 0, 'percent_active': True})
    assert time_entry.billed_hours(piece) == Decimal('1.17')


def test_an_invoice_line_set_to_zero_lets_its_hours_go(steve, hours_order):
    line = hours_order.lines.get()
    _approve(steve, _week_on(steve, line, [4]))
    invoice, _messages = _invoice(steve, hours_order)
    billed = invoice.lines.get()
    save_record(Actor(user=steve), {'model_name': 'invoice', 'id': invoice.pk,
                                    'lines': [{'_dirty': True, 'id': billed.pk, 'quantity': {'active': 0}}]})
    entry = TimeEntry.objects.get()
    assert (entry.status, entry.invoice_line_id, bool(entry.dt_approved)) == ('applied', None, True)


def test_a_line_that_let_its_hours_go_takes_no_typed_quantity(steve, hours_order):
    """L5-029: set to 0 and back, the line charged hours that To Invoice then billed again."""
    line = hours_order.lines.get()
    _approve(steve, _week_on(steve, line, [4]))
    invoice, _messages = _invoice(steve, hours_order)
    billed = invoice.lines.get()

    def put(active):
        return save_record(Actor(user=steve), {'model_name': 'invoice', 'id': invoice.pk, 'lines': [
            {'_dirty': True, 'id': billed.pk, 'quantity': {'active': active}}]})
    put(0)
    _refused('hours_recorded', put, 4)
    billed.refresh_from_db()
    assert billed.quantity['active'] == 0
    second, _messages = _invoice(steve, hours_order)              # billed once, on the next invoice
    assert second.lines.get().quantity['active'] == 4
    _refused('hours_recorded', put, 4)                              # and still not twice


def test_hours_applied_again_by_hand_let_the_line_take_its_quantity(steve, hours_order):
    line = hours_order.lines.get()
    _approve(steve, _week_on(steve, line, [4]))
    invoice, _messages = _invoice(steve, hours_order)
    billed = invoice.lines.get()
    save_record(Actor(user=steve), {'model_name': 'invoice', 'id': invoice.pk, 'lines': [
        {'_dirty': True, 'id': billed.pk, 'quantity': {'active': 0}}]})
    run_command(Actor(user=steve), 'apply_time', 'invoice', invoice.pk,
                {'entries': [TimeEntry.objects.get().pk], 'line': billed.pk})
    save_record(Actor(user=steve), {'model_name': 'invoice', 'id': invoice.pk, 'lines': [
        {'_dirty': True, 'id': billed.pk, 'quantity': {'active': 4}}]})
    billed.refresh_from_db()
    assert billed.quantity['active'] == 4 and TimeEntry.objects.get().invoice_line_id == billed.pk


def _seven_let_go(steve, hours_order):
    """7 hours worked (4 and 3), invoiced, and the line set to 0: (set quantity, put back, the entries by hours)."""
    _approve(steve, _week_on(steve, hours_order.lines.get(), [4, 3]))
    invoice, _messages = _invoice(steve, hours_order)
    billed = invoice.lines.get()

    def put(active):
        save_record(Actor(user=steve), {'model_name': 'invoice', 'id': invoice.pk, 'lines': [
            {'_dirty': True, 'id': billed.pk, 'quantity': {'active': active}}]})
        billed.refresh_from_db()
        return billed.quantity['active']

    def back(*hours):
        run_command(Actor(user=steve), 'apply_time', 'invoice', invoice.pk,
                    {'entries': [entry[h].pk for h in hours], 'line': billed.pk})
    entry = {int(e.hours): e for e in TimeEntry.objects.all()}
    assert put(0) == 0
    return put, back, entry


def _hours_billed():
    from apps.transactions.models import InvoiceLine
    return sum(line.quantity['active'] for line in InvoiceLine.objects.all())


def test_a_part_put_back_lets_only_that_part_be_typed(steve, hours_order):
    """Review of fix/s2-locks, B1: 3 of 7 hours put back turned the refusal off, and 11 were billed for 7."""
    put, back, _entry_of = _seven_let_go(steve, hours_order)
    back(3)
    _refused('hours_recorded', put, 7)
    assert put(3) == 3
    _invoice(steve, hours_order)                                  # the other 4, once
    _refused('hours_recorded', put, 7)
    assert _hours_billed() == 7


def test_a_second_zero_after_a_part_came_back_forgets_no_hours(steve, hours_order):
    put, back, _entry_of = _seven_let_go(steve, hours_order)
    back(3)
    put(3), put(0), back(3)
    _refused('hours_recorded', put, 7)
    back(4)
    assert put(7) == 7


def test_hours_let_go_and_marked_not_billable_still_hold_the_line(steve, hours_order):
    """Marked billable again after the quantity was typed, they would be billed again."""
    put, _back, entry = _seven_let_go(steve, hours_order)
    TimeEntry.objects.filter(pk=entry[4].pk).update(is_billable=False)
    TimeEntry.objects.filter(pk=entry[3].pk).update(is_dismissed=True)
    _refused('hours_recorded', put, 7)


# An hour is billed once, whatever line or invoice asks for it (review R3 of fix/rulings2: these ran 14 for 7).

def _type(steve, invoice_id, line, active, **more):
    """A line of the same work typed as a new line, with no document it came from."""
    save_record(Actor(user=steve), {'model_name': 'invoice', 'id': invoice_id, 'lines': [
        {'_dirty': True, 'item_fk_id': line.item_fk_id, 'item': dict(line.item), 'quantity': {'active': active},
         'price': {'unit': 150}, **more}]})


def _new_invoice(steve, customer_id):
    return save_record(Actor(user=steve), {'model_name': 'invoice', 'customer_id': customer_id, 'terms': 'N30',
                                           'attention': 'Pat'}).obj_id


@pytest.mark.parametrize('first', ['typed', 'deleted', 'billed'])
def test_hours_let_go_are_not_typed_on_a_new_line_of_the_invoice(steve, hours_order, first):
    from apps.transactions.models import InvoiceLine
    _seven_let_go(steve, hours_order)
    line = InvoiceLine.objects.get()
    if first == 'deleted':
        save_record(Actor(user=steve), {'model_name': 'invoice', 'id': line.invoice_id,
                                        'lines': [{'id': line.pk, '_delete': True}]})
    if first != 'typed':
        _invoice(steve, hours_order)                              # billed on the next invoice: no longer waiting
    refused = _refused('hours_recorded', _type, steve, line.invoice_id, line, 7)
    assert '7 hours of this work are recorded' in refused.message
    if first == 'typed':
        _invoice(steve, hours_order)
    assert _hours_billed() == 7


def test_a_line_deleted_with_its_hours_on_it_is_not_typed_again(steve, hours_order):
    _approve(steve, _week_on(steve, hours_order.lines.get(), [4, 3]))
    invoice, _messages = _invoice(steve, hours_order)
    line = invoice.lines.get()
    save_record(Actor(user=steve), {'model_name': 'invoice', 'id': invoice.pk, 'lines': [{'id': line.pk, '_delete': True}]})
    _invoice(steve, hours_order)
    _refused('hours_recorded', _type, steve, invoice.pk, line, 7)
    assert _hours_billed() == 7


@pytest.mark.parametrize('approved', [True, False])
def test_waiting_hours_are_not_typed_on_any_invoice_of_the_customer(steve, hours_order, approved):
    line = hours_order.lines.get()
    sheet = _week_on(steve, line, [4, 3])
    if approved:
        _approve(steve, sheet)
    other = _new_invoice(steve, hours_order.customer_id)
    _refused('hours_recorded', _type, steve, other, line, 7)
    _refused('hours_recorded', _type, steve, other, line, 7, refs={'source': {'quote_line_id': 1, 'order_line_id': 999}})
    if approved:
        _invoice(steve, hours_order)
        assert _hours_billed() == 7


def test_hours_nobody_recorded_and_other_customers_hours_do_not_hold_a_typed_line(steve, hours_order):
    from apps.orgs.models import OrgBase
    line = hours_order.lines.get()
    invoice = _new_invoice(steve, hours_order.customer_id)
    _type(steve, invoice, line, 2)
    _approve(steve, _week_on(steve, line, [4, 3]))
    stranger = OrgBase.objects.create(company='Stranger', org_type='customer', is_active=True)
    _type(steve, _new_invoice(steve, stranger.pk), line, 5)
    typed = Invoice.objects.get(pk=invoice).lines.get()

    def put(active, **more):
        save_record(Actor(user=steve), {'model_name': 'invoice', 'id': invoice, 'lines': [
            {'_dirty': True, 'id': typed.pk, 'quantity': {'active': active}, **more}]})
    put(2, price={'unit': 140})                                   # recorded later: the line still saves, and may fall
    _refused('hours_recorded', put, 3)
    put(1), put(-1)


def test_a_line_that_charges_fewer_hours_than_it_holds_keeps_the_rest(steve, hours_order):
    """3 of 7 taken off the line and typed on another: the first could be raised to its 7 again."""
    _approve(steve, _week_on(steve, hours_order.lines.get(), [4, 3]))
    invoice, _messages = _invoice(steve, hours_order)
    line = invoice.lines.get()

    def put(active):
        save_record(Actor(user=steve), {'model_name': 'invoice', 'id': invoice.pk, 'lines': [
            {'_dirty': True, 'id': line.pk, 'quantity': {'active': active}}]})
    put(4)
    _refused('hours_recorded', _type, steve, invoice.pk, line, 3)
    put(7)
    assert _hours_billed() == 7


@pytest.mark.parametrize('state', ['billed', 'let_go'])
def test_a_copy_of_an_invoice_bills_no_recorded_hours(steve, hours_order, state):
    from apps.transactions.models import InvoiceLine
    _seven_let_go(steve, hours_order)
    source = Invoice.objects.get()
    if state == 'billed':
        source, _messages = _invoice(steve, hours_order)
    made = run_command(Actor(user=steve), 'clone', 'invoice', source.pk, {})
    copy_line = InvoiceLine.objects.get(invoice_id=made['clone_id'])
    assert copy_line.quantity['active'] == 0
    assert any('copied at 0 hours' in m for m in made['messages']), made['messages']
    if state == 'let_go':
        _invoice(steve, hours_order)
    _refused('hours_recorded', _type, steve, made['clone_id'], copy_line, 7)
    with pytest.raises(Refused):
        save_record(Actor(user=steve), {'model_name': 'invoice', 'id': made['clone_id'], 'lines': [
            {'_dirty': True, 'id': copy_line.pk, 'quantity': {'active': 7}}]})
    assert _hours_billed() == 7


def test_a_copy_keeps_hours_nobody_recorded(steve, hours_order):
    invoice, _messages = _invoice(steve, hours_order)             # 40, no time behind them
    made = run_command(Actor(user=steve), 'clone', 'invoice', invoice.pk, {})
    assert Invoice.objects.get(pk=made['clone_id']).lines.get().quantity['active'] == 40


def test_which_invoice_let_the_hours_go_is_not_a_payloads_to_change(steve, hours_order):
    _seven_let_go(steve, hours_order)
    entry = TimeEntry.objects.first()
    held = entry.metadata['released']
    save_record(Actor(user=steve), {'model_name': 'time_entry', 'id': entry.pk, 'metadata': {'released': []}})
    entry.refresh_from_db()
    assert held and entry.metadata['released'] == held


def test_an_invoice_of_hours_posts_its_revenue_and_its_labor_cost(steve, hours_order, chart_of_accounts):
    from apps.accounts.models import GlJournal
    _approve(steve, _week_on(steve, hours_order.lines.get(), [6, 1.5]))
    invoice, _messages = _invoice(steve, hours_order)
    save_record(Actor(user=steve), {'id': invoice.pk, 'status': 'released'}, model_key='invoice')     # it is born planned
    run_command(Actor(user=steve), 'journalize', 'invoice', invoice.pk, {})
    posted = {(j.account, j.debit or 0, j.credit or 0)
              for j in GlJournal.objects.filter(source_model='invoice', source_id=invoice.pk)}
    assert posted == {('1100-accounts_receivable', 1125.0, 0), ('4000-sales_revenue', 0, 1125.0),
                      ('5000-cost_of_goods_sold', 450.0, 0), ('2160-labor_applied', 0, 450.0)}


# ── hours straight on an invoice ──────────────────────────────────────────────

@pytest.fixture
def direct(steve, task):
    """An approved week: Senior hours for the customer, hours with no destination, and hours for
    another customer."""
    from apps.orgs.models import OrgBase
    senior = _item('Senior', 'time-tracking', 175)
    senior.price = {'base': 175, 'wholesale': 140}
    senior.cost = {'standard': 60}
    senior.save(update_fields=['price', 'cost'])
    buyer = task['order'].customer
    other = OrgBase.objects.create(company='Someone Else', org_type='customer', is_active=True)
    sheet = _sheet(steve, [{'item_id': senior.pk, 'project_id': task['project'].pk, 'customer_id': buyer.pk},
                           {'project_id': task['pto'].pk},
                           {'item_id': senior.pk, 'customer_id': other.pk}])
    mine, nowhere, theirs = sheet.config['lines']
    ids = [_entry(steve, sheet, mine, 0, 2).pk, _entry(steve, sheet, mine, 1, 3).pk,
           _entry(steve, sheet, nowhere, 2, 1.5).pk, _entry(steve, sheet, theirs, 3, 4).pk]
    _approve(steve, sheet)
    made = save_record(Actor(user=steve), {'model_name': 'invoice', 'customer_id': buyer.pk, 'terms': 'N30', 'attention': 'Pat'})
    return {'senior': senior, 'sheet': sheet, 'invoice': Invoice.objects.get(pk=made.obj_id), 'ids': ids}


def _add(person, invoice, entries, **body):
    return run_command(Actor(user=person), 'add_time', 'invoice', invoice.pk, {'entries': entries, **body})


def test_ready_hours_go_straight_on_an_invoice_once(steve, task, direct, chart_of_accounts):
    from apps.accounts.models import GlJournal
    invoice, ids, senior = direct['invoice'], direct['ids'], direct['senior']
    waiting = run_command(Actor(user=steve), 'time_waiting', 'invoice', invoice.pk, {})['entries']
    assert [(w['id'], w['hours'], w['project'], w['destination']) for w in waiting] == [     # hours meant nowhere
        (ids[0], 2.0, 'Creek work', 'customer'), (ids[1], 3.0, 'Creek work', 'customer')]    # are not guessed at (Q534)
    _refused('time_elsewhere', _add, steve, invoice, ids[2:3])
    _refused('time_elsewhere', _add, steve, invoice, ids[3:])
    done = _add(steve, invoice, ids[:2], item=senior.pk)
    line = invoice.lines.get()
    assert (done['hours'], done['entries'], done['lines']) == (5.0, 2, [line.pk])
    assert set(TimeEntry.objects.filter(pk__in=ids[:2]).values_list('status', 'invoice_line_id')) == {('billed', line.pk)}
    assert run_command(Actor(user=steve), 'time_waiting', 'invoice', invoice.pk, {})['entries'] == []
    _refused('time_already_billed', _add, steve, invoice, ids[:1])
    save_record(Actor(user=steve), {'model_name': 'invoice', 'id': invoice.pk, 'lines': [{'id': line.pk, '_delete': True}]})
    assert set(TimeEntry.objects.filter(pk__in=ids[:2]).values_list('status', 'invoice_line_id')) == {('open', None)}
    _add(steve, invoice, ids[:2])
    save_record(Actor(user=steve), {'model_name': 'invoice', 'id': invoice.pk, 'status': 'released'})
    run_command(Actor(user=steve), 'journalize', 'invoice', invoice.pk, {})
    posted = {(j.account, j.debit or 0, j.credit or 0)
              for j in GlJournal.objects.filter(source_model='invoice', source_id=invoice.pk)}
    assert {('5000-cost_of_goods_sold', 300.0, 0), ('2160-labor_applied', 0, 300.0)} <= posted
    _refused('invoice_journalized', _add, steve, invoice, ids[2:3], item=senior.pk)


def test_an_agent_who_bills_hours_is_not_told_a_cost_was_not_saved(steve, direct):
    """Add Time builds the line, cost included. An agent is not shown cost, and was told "Not saved:
    the cost sent on the lines", a cost they never sent. The stored cost is the same as an admin's."""
    from apps.core.models import Contact
    invoice, ids, senior = direct['invoice'], direct['ids'], direct['senior']
    Invoice.objects.filter(pk=invoice.pk).update(security_level=1)
    agent = Contact.objects.create(email='agent@example.com', role='agent', is_staff=True)
    done = _add(agent, invoice, ids[:1])
    assert not any('Not saved' in str(m) for m in done['messages']), done['messages']
    theirs = invoice.lines.get()
    assert theirs.cost['unit'] == 60 and float(theirs.totals['cost']) == 120.0
    done = _add(steve, invoice, ids[1:2])
    mine = invoice.lines.exclude(pk=theirs.pk).get()
    assert mine.cost['unit'] == theirs.cost['unit']


def test_hours_on_an_invoice_are_at_the_customers_price(steve, direct):
    Invoice.objects.filter(pk=direct['invoice'].pk).update(price_level='wholesale')
    _add(steve, direct['invoice'], direct['ids'][:2])
    assert direct['invoice'].lines.get().price['unit'] == 140.0


def test_an_orders_hours_are_taken_on_the_order_not_an_invoice(steve, hours_order):
    """Q534 (Bill, 2026-12-23): an invoice's Add Time offers hours meant for it or its customer; hours meant
    for an order are applied on the order (Apply on My Week, or the order's Add Time) and billed by To Invoice."""
    line = hours_order.lines.get()
    _approve(steve, _week_on(steve, line, [3, 2]))
    made = save_record(Actor(user=steve), {'model_name': 'invoice', 'customer_id': hours_order.customer_id,
                                           'terms': 'N30', 'attention': 'Pat'})
    invoice = Invoice.objects.get(pk=made.obj_id)
    assert run_command(Actor(user=steve), 'time_waiting', 'invoice', invoice.pk, {})['entries'] == []
    _refused('time_elsewhere', _add, steve, invoice, list(TimeEntry.objects.values_list('pk', flat=True)))
    waiting = run_command(Actor(user=steve), 'time_waiting', 'order', hours_order.pk, {})['entries']
    assert {w['destination'] for w in waiting} == {'order'} and len(waiting) == 2
    done = run_command(Actor(user=steve), 'add_time', 'order', hours_order.pk, {'entries': [w['id'] for w in waiting]})
    assert done['hours'] == 5 and set(TimeEntry.objects.values_list('status', flat=True)) == {'applied'}
    assert run_command(Actor(user=steve), 'time_waiting', 'order', hours_order.pk, {})['entries'] == []
    billed = _invoice(steve, hours_order, apply=False)[0].lines.get()
    assert (billed.quantity['active'], billed.price['unit'], billed.refs['source']['order_line_id']) == (5, 150, line.pk)
    line.refresh_from_db()
    assert line.quantity['remaining'] == 35


def test_hours_an_invoice_may_not_take_are_refused_with_the_reason(steve, task, direct):
    invoice, ids, sheet = direct['invoice'], direct['ids'], direct['sheet']
    _refused('time_entries_needed', _add, steve, invoice, [])
    _refused('time_entry_not_found', _add, steve, invoice, [987654321])
    save_record(Actor(user=steve), {'model_name': 'time_entry', 'id': ids[0], 'hours': 4})     # a late change waits
    _refused('time_not_approved', _add, steve, invoice, ids[:1])
    save_record(Actor(user=steve), {'model_name': 'time_entry', 'id': ids[1], 'is_billable': False})
    _approve(steve, sheet)
    _refused('time_not_billable', _add, steve, invoice, ids[1:2])
    assert not invoice.lines.exists()


def test_anyone_who_edits_time_applies_late_hours_by_hand_to_a_line(steve, task, direct):
    """Q479 addendum, Q506: the entry is marked billed by the line, approval is left as it was, and
    the line's quantity is the person's. Not admin only."""
    invoice, ids = direct['invoice'], direct['ids']
    _add(steve, invoice, ids[:2])
    line = invoice.lines.get()
    sheet = direct['sheet']
    first = sheet.config['lines'][0]                                          # billed, so locked: a new line (+)
    save_record(Actor(user=steve), {'model_name': 'time_sheet', 'id': sheet.pk, 'config': {'lines': [
        *sheet.config['lines'], {**first, 'key': ''}]}})
    sheet.refresh_from_db()
    late = _entry(steve, sheet, sheet.config['lines'][-1], 4, 1)
    assert not late.dt_approved
    import importlib
    from django.apps import apps as django_apps
    from apps.core.services import access
    from tests.test_time_entry import _time_roles
    importlib.import_module('apps.core.migrations.0080_employee_roles_do_their_job').forward(django_apps, None)
    _time_roles()                                                            # what 0080 and 0073 give a company
    access.clear_cache()
    sam = _person('Sam', role='sales')
    done = run_command(Actor(user=sam), 'apply_time', 'invoice', invoice.pk, {'entries': [late.pk], 'line': line.pk})
    late.refresh_from_db(); line.refresh_from_db()
    assert (done['hours'], late.invoice_line_id, late.status, bool(late.dt_approved)) == (1, line.pk, 'billed', False)
    assert line.quantity['active'] == 5                                      # not changed by the server
    week = run_command(Actor(user=steve), 'week', 'time_sheet', sheet.pk, {})
    assert [(i['invoice_line'], i['hours'], i['difference']) for i in week['invoices']] == [(line.pk, 6.0, -1.0)]


def test_flagged_and_dismissed_hours_are_never_billed(steve, hours_order):
    line = hours_order.lines.get()
    sheet = _week_on(steve, line, [3, 2])
    first, second = TimeEntry.objects.order_by('dt_begin')
    _approve(steve, sheet)
    save_record(Actor(user=steve), {'model_name': 'time_entry', 'id': first.pk, 'status': 'delete'})
    save_record(Actor(user=steve), {'model_name': 'time_entry', 'id': second.pk, 'is_dismissed': True})
    _approve(steve, sheet)
    _refused('nothing_approved', _invoice, steve, hours_order)


# ── Q529: My Week names the order; the hours go to its line of their item ─────────────
def _product_line_order(steve, hours_order):
    """hours_order with a product line first, so 'the only line' is never the hours' line."""
    from apps.products.models import Item
    widget = Item.objects.create(name='Widget', sku='AF-WIDGET', kind='product', uom='EA', price={'base': 20})
    save_record(Actor(user=steve), {'model_name': 'order', 'id': hours_order.pk, 'lines': [{
        '_dirty': True, 'item_fk_id': widget.pk, 'item': {'id': widget.pk, 'item_id': widget.pk, 'description': 'Widget'},
        'quantity': {'active': 3}, 'price': {'unit': 20}}]})
    return hours_order


def test_the_order_line_of_the_hours_item_is_found_not_another(steve, hours_order):
    order = _product_line_order(steve, hours_order)
    creek = order.lines.get(item_fk__sku='SVC-CREEK')
    got = run_command(Actor(user=steve), 'time_line', 'order', order.pk, {'item': creek.item_fk_id})
    assert (got['order_line'], got['created']) == (creek.pk, False)


def test_an_order_without_a_line_of_the_item_gets_one_at_zero_with_a_note(steve, hours_order):
    from apps.transactions.models import OrderLine
    order = _product_line_order(steve, hours_order)
    elec = _item('Elec', 'time-tracking', 125)
    got = run_command(Actor(user=steve), 'time_line', 'order', order.pk, {'item': elec.pk})
    line = OrderLine.objects.get(pk=got['order_line'])
    assert got['created'] and line.item_fk_id == elec.pk and float(line.quantity['active']) == 0
    assert 'Q529' in line.comments['process'][-1]['mgs']
    again = run_command(Actor(user=steve), 'time_line', 'order', order.pk, {'item': elec.pk})
    assert (again['order_line'], again['created']) == (line.pk, False)          # one line per item


def test_a_product_takes_no_hours(steve, hours_order):
    order = _product_line_order(steve, hours_order)
    widget = order.lines.get(item_fk__sku='AF-WIDGET').item_fk
    _refused('time_item_not_hours', run_command, Actor(user=steve), 'time_line', 'order', order.pk, {'item': widget.pk})


def test_apply_puts_the_hours_on_a_line_added_for_them_and_locks_the_line(steve, hours_order):
    """Bill, 2026-12-23: typing changes My Week only; Apply puts approved hours on the order and the line
    locks; To Invoice bills them."""
    from apps.transactions.models import OrderLine
    order = _product_line_order(steve, hours_order)
    elec = _item('Elec', 'time-tracking', 125)
    elec.flags = {**(elec.flags or {}), 'not_tracked': True}             # as every time item in wc_demo
    elec.save()
    line = OrderLine.objects.get(pk=run_command(Actor(user=steve), 'time_line', 'order', order.pk,
                                                {'item': elec.pk})['order_line'])
    person = _person('elec')
    sheet = _week_on(person, line, [2, 3])
    key = sheet.config['lines'][0]['key']
    line.refresh_from_db()
    assert float(line.quantity['active']) == 0                                # typing changes My Week only
    _refused('nothing_to_apply', run_command, Actor(user=person), 'apply', 'time_sheet', sheet.pk, {'line': key})
    _approve(steve, sheet)
    done = run_command(Actor(user=person), 'apply', 'time_sheet', sheet.pk, {'line': key})
    assert (done['hours'], done['to']) == (5, order.ida) and 'locked' in done['message']
    line.refresh_from_db()
    assert float(line.quantity['active']) == 5 and 'Q529' in line.comments['process'][-1]['mgs']
    entry = TimeEntry.objects.filter(order_line=line).order_by('pk').last()
    _refused('time_applied', save_record, Actor(user=person), {'model_name': 'time_entry', 'id': entry.pk, 'hours': 1})
    _refused('time_line_applied', _entry, person, sheet, sheet.config['lines'][0], 3, 2)
    _refused('time_line_applied', save_record, Actor(user=person), {'model_name': 'time_sheet', 'id': sheet.pk,
             'config': {'lines': [{**sheet.config['lines'][0], 'is_billable': False}]}})
    invoice, messages = _invoice(steve, order, apply=False)
    billed = invoice.lines.get(item_fk_id=elec.pk)
    assert float(billed.quantity['active']) == 5
    assert set(TimeEntry.objects.filter(order_line=line).values_list('invoice_line_id', flat=True)) == {billed.pk}
    line.refresh_from_db()
    assert float(line.quantity['active']) == 5 and 'raised' not in ' '.join(messages)


def test_approved_hours_not_applied_are_not_invoiced_and_are_named(steve, hours_order):
    line = hours_order.lines.get()
    _approve(steve, _week_on(steve, line, [3]))
    refused = _refused('nothing_approved', _invoice, steve, hours_order, apply=False)
    assert '3 approved hours are not applied yet' in refused.message


@pytest.mark.parametrize('by', ['my_week', 'add_time'])
def test_a_journalized_order_takes_no_hours_and_locks_none(steve, hours_order, by):
    """My Week's Apply stamped the hours applied to a journalized order, which makes no invoice: locked,
    and never billed. Add Time refused; now both do, in apply_to_order (L5-005)."""
    line = hours_order.lines.get()
    sheet = _week_on(steve, line, [3])
    _approve(steve, sheet)
    Order.objects.filter(pk=hours_order.pk).update(dt_journaled=1790000000000)
    if by == 'my_week':
        asked = ('apply', 'time_sheet', sheet.pk, {'line': sheet.config['lines'][0]['key']})
    else:
        asked = ('add_time', 'order', hours_order.pk, {'entries': list(sheet.entries.values_list('pk', flat=True))})
    refused = _refused('order_journalized', run_command, Actor(user=steve), *asked)
    assert refused.status == 409 and hours_order.ida in refused.message
    entry = TimeEntry.objects.get(time_sheet_id=sheet.pk)
    assert not entry.dt_applied and entry.dt_approved
    line.refresh_from_db()
    assert float(line.quantity['active']) == 40


def test_apply_takes_no_customer_line(steve, hours_order):
    sheet = _sheet(steve, [{'customer_id': hours_order.customer_id, 'item_id': hours_order.lines.get().item_fk_id}])
    _refused('apply_needs_document', run_command, Actor(user=steve), 'apply', 'time_sheet', sheet.pk,
             {'line': sheet.config['lines'][0]['key']})


def test_a_production_person_who_types_hours_finds_the_line(steve, hours_order):
    import importlib
    from django.apps import apps as django_apps
    from apps.core.services import access
    from tests.test_time_entry import _time_roles
    importlib.import_module('apps.core.migrations.0080_employee_roles_do_their_job').forward(django_apps, None)
    _time_roles()                                                            # what 0080 and 0073 give a company
    access.clear_cache()
    order = _product_line_order(steve, hours_order)
    worker = _person('worker', role='production')
    creek = order.lines.get(item_fk__sku='SVC-CREEK')
    got = run_command(Actor(user=worker), 'time_line', 'order', order.pk, {'item': creek.item_fk_id})
    assert got['order_line'] == creek.pk


def test_a_new_line_never_repeats_a_number_when_the_stored_next_number_is_stale(steve, hours_order):
    Order.objects.filter(pk=hours_order.pk).update(line_increment=10)        # as 109 wc_demo documents
    order = _product_line_order(steve, Order.objects.get(pk=hours_order.pk))
    numbers = list(order.lines.order_by('pk').values_list('line_number', flat=True))
    assert len(numbers) == len(set(numbers)) == 2


def test_applied_hours_past_a_quoted_line_raise_it_to_the_hours_never_on_top(steve, hours_order):
    """Q531 (Bill, 2026-12-23: "raise to 9"): 6 quoted, 9 worked becomes 9, with the overship notes;
    hours under the quote change nothing; To Invoice then raises nothing more."""
    line = hours_order.lines.get()
    save_record(Actor(user=steve), {'model_name': 'order', 'id': hours_order.pk, 'lines': [
        {'_dirty': True, 'id': line.pk, 'quantity': {'active': 6}}]})
    _approve(steve, _week_on(steve, line, [4]))
    _apply(hours_order)
    line.refresh_from_db()
    assert float(line.quantity['active']) == 6                               # under the quote: unchanged
    _approve(steve, _week_on(steve, line, [5], week=1))
    _apply(hours_order)
    line.refresh_from_db()
    assert float(line.quantity['active']) == 9                               # 4 + 5 = 9, not 6 + 9
    assert 'raised from 6 to 9' in line.comments['process'][-1]['mgs'] and 'Q531' in line.comments['process'][-1]['mgs']
    assert 'raised from 6 to 9' in line.comments['public'][-1]['mgs']
    invoice, messages = _invoice(steve, hours_order, apply=False)
    assert float(invoice.lines.get().quantity['active']) == 9 and 'raised' not in ' '.join(messages)
    line.refresh_from_db()
    assert float(line.quantity['active']) == 9


def test_an_orders_add_time_takes_hours_on_its_line_with_no_item(steve, hours_order):
    """Hours already on one of the order's lines need no time item: they take the line's."""
    line = hours_order.lines.get()
    sheet = _sheet(steve, [{'order_line': line.pk}])
    on_line = _entry(steve, sheet, sheet.config['lines'][0], 0, 2)
    TimeEntry.objects.filter(pk=on_line.pk).update(item=None)
    _approve(steve, sheet)
    done = run_command(Actor(user=steve), 'add_time', 'order', hours_order.pk, {'entries': [on_line.pk]})
    assert done['lines'] == [line.pk]


def test_a_line_raised_by_clock_hours_counts_them_as_the_invoice_will(steve, hours_order):
    """A clock's 0.02 h bills as one 15-minute step (0.25); the line is raised by what the invoice takes,
    so To Invoice raises it no further (1097-so, 2026-12-23: raised to 16.02, then billed 16.25)."""
    from apps.transactions.services.time_billing import cover_order_line
    line = hours_order.lines.get()
    save_record(Actor(user=steve), {'model_name': 'order', 'id': hours_order.pk, 'lines': [
        {'_dirty': True, 'id': line.pk, 'quantity': {'active': 0.01}}]})
    sheet = _week_on(steve, line, [0.02])
    _approve(steve, sheet)
    _apply(hours_order)
    TimeEntry.objects.filter(time_sheet=sheet).update(source='clock')       # as the clock on 1097-so
    cover_order_line(line.pk)
    line.refresh_from_db()
    assert float(line.quantity['active']) == 0.25


def test_add_time_shows_the_customers_hours_aimed_elsewhere_without_offering_them(steve, hours_order):
    """Bill, 2026-12-23: hours aimed at the customer's other documents are shown, read only, naming the
    document to open; they are not offered to be taken here."""
    line = hours_order.lines.get()
    _approve(steve, _week_on(steve, line, [3]))
    invoice = Invoice.objects.get(pk=save_record(Actor(user=steve), {
        'model_name': 'invoice', 'customer_id': hours_order.customer_id, 'terms': 'N30', 'attention': 'Pat'}).obj_id)
    seen = run_command(Actor(user=steve), 'time_waiting', 'invoice', invoice.pk, {})
    assert seen['entries'] == []
    assert [(e['order'], e['order_id'], e['hours'], e['is_applied']) for e in seen['elsewhere']] == [
        (hours_order.ida, hours_order.pk, 3.0, False)]
    assert run_command(Actor(user=steve), 'time_waiting', 'order', hours_order.pk, {})['elsewhere'] == []


def test_apply_sends_a_sheet_lines_hours_to_the_invoice_it_names(steve, task, direct):
    """Goes to an invoice: the hours are billed on it. Run through the door, so what the command
    writes is held to its registration (tests/command_writes.py)."""
    invoice, senior = direct['invoice'], direct['senior']
    sheet = _sheet(steve, [{'item_id': senior.pk, 'invoice_id': invoice.pk}], moment=_ms(MONDAY + dt.timedelta(days=7), 12))
    line = sheet.config['lines'][0]
    _entry(steve, sheet, line, 7, 2)
    _approve(steve, sheet)

    done = run_command(Actor(user=steve), 'apply', 'time_sheet', sheet.pk, {'line': line['key']})

    assert (done['applied'], done['hours'], done['to']) == (1, 2, invoice.ida)
    billed = invoice.lines.get(item_fk_id=senior.pk)
    assert float(billed.quantity['active']) == 2
    assert set(TimeEntry.objects.filter(time_sheet_id=sheet.pk).values_list('invoice_line_id', flat=True)) == {billed.pk}


# ── a quantity named for a line of hours ──────────────────────────────────────

def test_to_invoice_takes_no_named_quantity_for_hours(steve, hours_order):
    """It billed the named 2 and marked all 8 hours billed: 6 were lost (found 2026-12-26)."""
    line = hours_order.lines.get()
    _approve(steve, _week_on(steve, line, [6, 2]))
    refused = _refused('hours_by_entry', _invoice, steve, hours_order, lines=[{'line_id': line.pk, 'qty': 2}])
    assert refused.status == 409 and 'approved time entries' in refused.message and 'Creek' in refused.message
    assert not Invoice.objects.exists() and not TimeEntry.objects.filter(status='billed').exists()
    invoice, _said = _invoice(steve, hours_order, lines=[{'line_id': line.pk}])       # named without one: all its hours
    assert invoice.lines.get().quantity['active'] == 8
    assert set(TimeEntry.objects.values_list('status', 'invoice_line__invoice_id')) == {('billed', invoice.pk)}


def test_to_invoice_says_the_hours_notes_when_the_lines_are_named(steve, hours_order):
    """The notes were said only when no lines were named, so hours still waiting went unsaid (L5-028)."""
    line = hours_order.lines.get()
    _approve(steve, _week_on(steve, line, [3]))
    _apply(hours_order)
    _week_on(steve, line, [2], week=1)                                       # typed, not approved
    invoice, said = _invoice(steve, hours_order, apply=False, lines=[{'line_id': line.pk}])
    note = next((m for m in said if '3 approved hours invoiced' in m), '')
    assert '2 hours are not approved yet' in note, said
    assert any(note in e['mgs'] for e in invoice.comments['process']), 'kept on the invoice too'


def test_a_named_quantity_of_hours_elsewhere_marks_no_time_billed(steve, hours_order):
    """A quote agrees hours and a purchase buys them: no time entry is on either, so the quantity stands."""
    from apps.orgs.models import OrgBase
    from apps.transactions.models import Order, Purchase, Quote
    me, line = Actor(user=steve), hours_order.lines.get()
    _approve(steve, _week_on(steve, line, [6, 2]))
    _apply(hours_order)
    vendor = OrgBase.objects.create(company='Subcontractor', org_type='vendor', is_active=True)
    bought = run_command(me, 'to_purchase', 'order', hours_order.pk, {'lines': [{'line_id': line.pk, 'qty': 2}], 'vendor_id': vendor.pk})
    quote = Quote.objects.get(pk=save_record(me, {
        'model_name': 'quote', 'customer_id': hours_order.customer_id, 'terms': 'N30', 'attention': 'Pat', 'lines': [{
            '_dirty': True, 'item_fk_id': line.item_fk_id, 'item': line.item, 'quantity': {'active': 10}, 'price': {'unit': 150}}]}).obj_id)
    named = {'lines': [{'line_id': quote.lines.get().pk, 'qty': 2}]}
    made = [Purchase.objects.get(pk=bought['purchase_id']),
            Order.objects.get(pk=run_command(me, 'to_order', 'quote', quote.pk, named)['order_id']),
            Invoice.objects.get(pk=run_command(me, 'to_invoice', 'quote', quote.pk, named)['invoice_id'])]
    assert [d.lines.get().quantity['active'] for d in made] == [2, 2, 2]
    assert not TimeEntry.objects.filter(invoice_line__isnull=False).exists()
    assert _invoice(steve, hours_order)[0].lines.get().quantity['active'] == 8          # still all there to bill
