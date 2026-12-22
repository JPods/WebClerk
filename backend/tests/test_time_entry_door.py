"""One time entry: a person, a destination and a source (Bill, 2026-12-21)."""
import datetime as dt
from decimal import Decimal

import pytest

from apps.core.models import Action
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.transactions.models import TimeEntry
from apps.transactions.services import time_entry
from tests.test_time_entry import MONDAY, _ms, _person, new_york, steve, task  # noqa: F401 (fixtures)

pytestmark = pytest.mark.django_db
HOUR = 3600000
CLEAR = {'mode': 'delete'}                # the door's word for emptying a field


def _save(person, server_set=None, actor=None, **row):
    pk = save_record(actor or Actor(user=person), {'model_name': 'time_entry', **row}, server_set=server_set).obj_id
    return TimeEntry.objects.get(pk=pk)


def _system(entry, **marks):
    return _save(None, server_set=marks, actor=Actor.system(source='command'), id=entry.pk)


def _refused(code, fn, *a, **k):
    with pytest.raises(Refused) as refused:
        fn(*a, **k)
    assert refused.value.code == code


def test_typed_hours_are_a_day_and_one_entry_per_line(steve, task):
    line = task['line'].pk
    entry = _save(steve, dt_begin=_ms(MONDAY, 15), hours=2.5, line_key='a', order_line=line)
    assert (entry.source, entry.dt_begin, entry.dt_end) == ('typed', _ms(MONDAY), None)
    assert (entry.hours, entry.amount, entry.dt_approved) == (Decimal('2.50'), Decimal('250.00'), 0)
    _refused('time_entry_exists', _save, steve, dt_begin=_ms(MONDAY, 9), hours=1, line_key='a', order_line=line)
    _save(steve, dt_begin=_ms(MONDAY), hours=1, line_key='b', order_line=line)      # the same work on another line
    _save(_person('Travis'), dt_begin=_ms(MONDAY), hours=1, line_key='a', order_line=line)
    first, second = (_save(steve, dt_begin=_ms(MONDAY), hours=1, order_line=line) for _ in range(2))
    assert first.line_key and first.line_key != second.line_key


def test_a_person_cannot_write_what_the_server_keeps(steve, task):
    entry = _save(steve, dt_begin=_ms(MONDAY), hours=1, line_key='a', order_line=task['line'].pk)
    entry = _save(steve, id=entry.pk, source='clock', dt_end=9, percent_active=3, amount=999, status='billed')
    assert (entry.source, entry.dt_approved, entry.dt_end, entry.percent_active) == ('typed', 0, None, None)
    assert (entry.amount, entry.status) == (Decimal('100.00'), 'open')
    _refused('system_field', _save, steve, id=entry.pk, dt_approved=5)


def test_hours_go_to_one_place_that_exists(steve, task):
    customer, item = task['order'].customer_id, {'project_id': task['project'].pk}
    entry = _save(steve, dt_begin=_ms(MONDAY), hours=1, line_key='a', customer_id=customer, **item)
    assert entry.customer_id == customer
    _refused('time_one_destination', _save, steve, id=entry.pk, order_line=task['line'].pk)
    moved = _save(steve, id=entry.pk, order_line=task['line'].pk, customer_id=CLEAR)
    assert (moved.order_line_id, moved.customer_id) == (task['line'].pk, None)
    _refused('time_destination_not_found', _save, steve, dt_begin=_ms(MONDAY), hours=1, invoice_id=99999999, **item)


def test_a_change_after_approval_clears_it_but_notes_and_billing_do_not(steve, task):
    entry = _save(steve, dt_begin=_ms(MONDAY), hours=1, line_key='a', order_line=task['line'].pk)
    assert _system(entry, dt_approved=77).dt_approved == 77
    assert _save(steve, id=entry.pk, notes='Site visit').dt_approved == 77
    assert _save(steve, id=entry.pk, hours=2).dt_approved == 0
    assert _system(entry, dt_approved=78).dt_approved == 78
    assert _save(steve, id=entry.pk, is_billable=False).dt_approved == 0


def test_billed_hours_are_locked_until_the_server_lets_them_go(steve, task):
    from apps.core.services.delete import delete_record
    from apps.transactions.models import Invoice, InvoiceLine
    order = task['order']
    invoice = Invoice.objects.create(customer=order.customer, company=order.company, attention='Pat Buyer')
    line = InvoiceLine.objects.create(invoice=invoice, line_number=1, quantity={'active': 1}, price={'unit': 100.0})
    entry = _save(steve, dt_begin=_ms(MONDAY), hours=1, line_key='a', order_line=task['line'].pk)
    _system(entry, dt_approved=77)
    billed = _system(entry, invoice_line_id=line.pk)
    assert (billed.status, billed.dt_approved) == ('billed', 77)
    _refused('time_billed', _save, steve, id=entry.pk, hours=2)
    _refused('time_billed', delete_record, Actor(user=steve), 'time_entry', entry.pk)
    assert _save(steve, id=entry.pk, notes='Seen').notes == 'Seen'
    freed = _system(entry, invoice_line_id=CLEAR)
    assert (freed.status, freed.dt_approved, freed.invoice_line_id) == ('open', 77, None)


def test_hours_are_the_savers_unless_another_person_is_named(steve, task):
    travis, work = _person('Travis'), {'dt_begin': _ms(MONDAY), 'hours': 1, 'project_id': task['pto'].pk}
    assert _save(steve, **work).contact_id == steve.pk
    entry = _save(steve, contact=travis.pk, **work)
    assert entry.contact_id == travis.pk
    assert _save(steve, id=entry.pk, hours=2).contact_id == travis.pk
    _refused('time_needs_person', _save, None, actor=Actor.system(source='command'), **work)


def test_a_clock_is_a_period_the_server_measures(steve, task, monkeypatch):
    action = Action.objects.create(action={'en': 'Fix the pump'}, project_id=task['project'].pk)
    begin = _ms(MONDAY, 23)                                          # crosses midnight, counts on Monday
    clock = {'source': 'clock', 'action_id': action.pk, 'contact_id': steve.pk}
    entry = _save(None, actor=Actor.system(source='command'), dt_begin=begin, server_set=clock)
    assert (entry.hours, entry.percent_active, entry.dt_begin) == (Decimal('0'), 100, begin)
    stopped = _system(entry, dt_end=begin + 2 * HOUR, percent_active=50)
    assert stopped.hours == Decimal('1.00')
    monkeypatch.setattr(time_entry, 'time_rules', lambda: {'round_minutes': 15, 'percent_active': False})
    assert _system(entry, dt_end=begin + 3 * HOUR).hours == Decimal('3.00')
    _refused('clock_order', _system, entry, dt_end=begin - 1)
    _refused('time_entry_exists', _save, None, actor=Actor.system(source='command'), dt_begin=begin, server_set=clock)
