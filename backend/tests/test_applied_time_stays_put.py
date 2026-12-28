"""Hours go where their line says, and applied hours stay where they are (L5-002, L5-003, L5-004, L5-007)."""
import datetime as dt
from decimal import Decimal

import pytest

from apps.core.models import Action
from apps.core.services.delete import delete_record
from apps.core.services.door import Actor
from apps.core.services.save import save_record
from apps.core.services.verbs import run_command
from apps.transactions.models import Invoice, TimeEntry, TimeSheet
from tests.test_time_billing import _add, _apply, _week_on, direct, hours_order  # noqa: F401
from tests.test_time_entry import (MONDAY, _approve, _clock, _entry, _ms, _person, _refused, _sheet,  # noqa: F401
                                   _week, new_york, steve, task)

pytestmark = pytest.mark.django_db


def _typed(person, sheet, day, **more):
    """A cell as the page sends it: the line's key and what was typed, nothing the line already says."""
    return TimeEntry.objects.get(pk=save_record(Actor(user=person), {
        'model_name': 'time_entry', 'contact': sheet.contact_id, 'time_sheet': sheet.pk,
        'line_key': sheet.config['lines'][0]['key'], 'dt_begin': _ms(MONDAY + dt.timedelta(days=day), 12), **more}).obj_id)


# ── L5-004: applied hours and the clock ───────────────────────────────────────

@pytest.fixture
def applied_clock(steve, hours_order):
    """Two clocked hours on an action, approved and applied to the order."""
    line = hours_order.lines.get()
    action = Action.objects.create(action={'en': 'Survey'})
    entry = _clock(steve, action, _ms(MONDAY, 9), _ms(MONDAY, 11))
    save_record(Actor.system(source='command'), {'model_name': 'time_entry', 'id': entry.pk},
                server_set={'order_line_id': line.pk, 'dt_approved': 1})
    _apply(hours_order)
    entry.refresh_from_db()
    assert entry.dt_applied
    return {'action': action, 'entry': entry, 'line': line}


def test_the_clock_does_not_change_or_remove_applied_hours(steve, applied_clock):
    action, entry = applied_clock['action'], applied_clock['entry']
    me = Actor(user=steve)
    _refused('time_applied', run_command, me, 'clock_change', 'action', action.pk,
             {'span': entry.pk, 'dt_out': _ms(MONDAY, 15)})
    _refused('time_applied', run_command, me, 'clock_change', 'action', action.pk, {'span': entry.pk, 'percent_active': 50})
    _refused('time_applied', run_command, me, 'clock_remove', 'action', action.pk, {'span': entry.pk})
    entry.refresh_from_db()
    assert entry.hours == 2 and entry.dt_approved and entry.dt_applied
    run_command(me, 'clock_change', 'action', action.pk, {'span': entry.pk, 'reason': 'north bank'})     # a note is no change


def test_an_admin_deleting_applied_hours_takes_them_off_the_order_line(steve, hours_order):
    from tests.test_time_entry import _item
    from apps.transactions.models import OrderLine
    elec = _item('Elec', 'time-tracking', 125)
    line = OrderLine.objects.get(pk=run_command(Actor(user=steve), 'time_line', 'order', hours_order.pk,
                                                {'item': elec.pk})['order_line'])
    sheet = _week_on(steve, line, [2, 3])
    _approve(steve, sheet)
    run_command(Actor(user=steve), 'apply', 'time_sheet', sheet.pk, {'line': sheet.config['lines'][0]['key']})
    line.refresh_from_db()
    assert float(line.quantity['active']) == 5
    delete_record(Actor(user=steve), 'time_entry', TimeEntry.objects.get(hours=2).pk)
    line.refresh_from_db()
    assert float(line.quantity['active']) == 3


# ── L5-007: applying by hand asks what Add Time asks ──────────────────────────

def test_applying_by_hand_refuses_what_add_time_refuses(steve, task, direct):
    from apps.orgs.models import OrgBase
    invoice, ids = direct['invoice'], direct['ids']
    _add(steve, invoice, ids[:1])
    line = invoice.lines.get()

    def by_hand(entry):
        return run_command(Actor(user=steve), 'apply_time', 'invoice', invoice.pk, {'entries': [entry.pk], 'line': line.pk})

    def hours(**where):
        sheet = _sheet(steve, [{'project_id': task['pto'].pk, 'is_billable': True, **where}],
                       _ms(MONDAY + dt.timedelta(days=7 * hours.week), 12))
        hours.week += 1
        return _entry(steve, sheet, sheet.config['lines'][0], 7 * (hours.week - 1), 1)
    hours.week = 1

    other = OrgBase.objects.create(company='Another Buyer', org_type='customer', is_active=True)
    _refused('time_elsewhere', by_hand, hours(customer_id=other.pk))
    _refused('time_elsewhere', by_hand, hours(invoice_id=Invoice.objects.create(customer=other).pk))
    _refused('time_not_billable', by_hand, hours(is_billable=False))
    _refused('time_still_running', by_hand, _clock(steve, Action.objects.create(action={'en': 'Now'}), _ms(MONDAY, 9)))
    nowhere = hours()
    Invoice.objects.filter(pk=invoice.pk).update(dt_journaled=1)
    _refused('invoice_journalized', by_hand, nowhere)
    Invoice.objects.filter(pk=invoice.pk).update(dt_journaled=0)
    by_hand(nowhere)                                                 # hours that go nowhere yet: the person's to place
    nowhere.refresh_from_db()
    assert nowhere.invoice_line_id == line.pk


# ── L5-002: a day goes where its line goes ────────────────────────────────────

def test_a_day_that_began_as_a_note_goes_where_its_line_goes(steve, hours_order):
    line = hours_order.lines.get()
    sheet = _sheet(steve, [{'order_line': line.pk, 'is_billable': True}])
    day = _typed(steve, sheet, 0, hours=0, notes='rained out')
    assert (day.order_line_id, day.is_billable) == (line.pk, True)
    TimeEntry.objects.filter(pk=day.pk).update(order_line_id=None, project_id=None, item_id=line.item_fk_id)   # as such days were stored
    save_record(Actor(user=steve), {'model_name': 'time_entry', 'id': day.pk, 'hours': 4})
    _approve(steve, sheet)
    done = run_command(Actor(user=steve), 'apply', 'time_sheet', sheet.pk, {'line': sheet.config['lines'][0]['key']})
    day.refresh_from_db()
    assert (done['to'], done['hours'], day.order_line_id) == (hours_order.ida, 4, line.pk)


def test_what_a_save_says_stands_over_the_line(steve, hours_order):
    line = hours_order.lines.get()
    sheet = _sheet(steve, [{'item_id': line.item_fk_id, 'order_line': line.pk}])
    day = _typed(steve, sheet, 0, hours=1, customer_id=hours_order.customer_id, is_billable=False)
    assert (day.order_line_id, day.customer_id, day.is_billable) == (None, hours_order.customer_id, False)


# ── L5-003: a deleted document does not lock the week ─────────────────────────

def test_a_week_opens_and_saves_when_an_invoice_it_names_is_deleted(steve, task):
    invoice = Invoice.objects.create(customer_id=task['order'].customer_id)
    sheet = _sheet(steve, [{'project_id': task['pto'].pk, 'invoice_id': invoice.pk, 'is_billable': True}])
    day = _entry(steve, sheet, sheet.config['lines'][0], 0, 3)
    gone = invoice.pk
    Invoice.objects.filter(pk=gone).delete()
    week = _week(steve, sheet)
    assert [(l['invoice_id'], l['gone']) for l in week['lines']] == [(gone, ['invoice_id'])]
    assert _approve(steve, sheet)['approved'] == 1
    key = week['lines'][0]['key']
    refused = _refused('time_destination_not_found', run_command, Actor(user=steve), 'apply', 'time_sheet', sheet.pk, {'line': key})
    assert 'was deleted' in refused.message
    lines = [*week['lines'], {'project_id': task['pto'].pk}]                        # another line is still added
    save_record(Actor(user=steve), {'model_name': 'time_sheet', 'id': sheet.pk, 'config': {'lines': lines}})
    lines[0] = {**lines[0], 'invoice_id': gone + 1}                                  # what is newly named must exist
    _refused('time_destination_not_found', save_record, Actor(user=steve),
             {'model_name': 'time_sheet', 'id': sheet.pk, 'config': {'lines': lines}})
    lines[0] = {**lines[0], 'invoice_id': None, 'customer_id': task['order'].customer_id}
    save_record(Actor(user=steve), {'model_name': 'time_sheet', 'id': sheet.pk, 'config': {'lines': lines}})
    day.refresh_from_db()
    assert (day.invoice_id, day.customer_id, day.hours) == (None, task['order'].customer_id, Decimal('3'))
    assert 'gone' not in TimeSheet.objects.get(pk=sheet.pk).config['lines'][0]
