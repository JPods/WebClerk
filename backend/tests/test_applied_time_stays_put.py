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
