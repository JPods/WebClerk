"""Time: a person's week sheet, and the entries its approval writes (Bill, 2026-12-14)."""
import datetime as dt
import uuid
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from apps.core.models import Contact
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.core.services.verbs import run_command
from apps.transactions.models import Order, OrderLine, TimeEntry, TimeSheet
from apps.transactions.models.project import Project
from apps.transactions.services import time_sheet as sheets

pytestmark = pytest.mark.django_db
NY = ZoneInfo('America/New_York')
MONDAY = dt.date(2026, 12, 14)


def _ms(day, hour=0, minute=1, tz=NY):
    return int(dt.datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz).timestamp() * 1000)


@pytest.fixture(autouse=True)
def new_york(monkeypatch):
    monkeypatch.setattr(sheets, 'company_zone', lambda: NY)


def _person(name, role='admin'):
    return Contact.objects.create(email=f'{name}-{uuid.uuid4().hex[:8]}@example.com', role=role, attention=name)


@pytest.fixture
def steve():
    return _person('Steve')


@pytest.fixture
def task():
    """A contract task line sold as hours at 100, on an order its project lists."""
    from apps.orgs.models import OrgBase
    buyer = OrgBase.objects.create(company='Time Buyer', org_type='customer', is_active=True)
    project = Project.objects.create(name='Creek work')
    order = Order.objects.create(customer=buyer, ida=f'{uuid.uuid4().hex[:6]}-so', attention='Pat Buyer',
                                 company={'id': buyer.pk, 'name': 'Time Buyer'},
                                 refs={'links': {'project': [{'id': project.pk}]}})
    line = OrderLine.objects.create(order=order, line_number=1, quantity={'active': 40},
                                    price={'unit': 100.0, 'is_fixed': True})
    return {'line': line, 'order': order, 'project': project, 'pto': Project.objects.create(name='PTO')}


def _sheet(person, lines, moment=None, **more):
    row = {'model_name': 'time_sheet', 'dt_begin': moment or _ms(MONDAY, 12), 'config': {'lines': lines}, **more}
    return TimeSheet.objects.get(pk=save_record(Actor(user=person), row).obj_id)


def _approve(person, sheet):
    return run_command(Actor(user=person), 'approve', 'time_sheet', sheet.pk, {})


# ── the week ──────────────────────────────────────────────────────────────────

def test_a_week_begins_at_one_past_midnight_on_monday_in_the_companys_time(steve, task):
    # Any moment in the week names it: Wednesday afternoon, or late Sunday night in New York
    # (already Monday in UTC).
    for moment in (_ms(dt.date(2026, 12, 16), 15), _ms(dt.date(2026, 12, 20), 23, 30)):
        TimeSheet.objects.all().delete()
        sheet = _sheet(steve, [{'project_id': task['pto'].pk}], moment)
        assert sheet.dt_begin == _ms(MONDAY)
    assert sheet.contact_id == steve.pk and sheet.status == 'open'


def test_one_sheet_per_person_per_week(steve, task):
    first = _sheet(steve, [{'project_id': task['pto'].pk}])
    with pytest.raises(Refused) as refused:
        _sheet(steve, [], _ms(dt.date(2026, 12, 18), 9))
    assert refused.value.code == 'sheet_exists' and refused.value.details['id'] == first.pk
    _sheet(_person('Travis'), [])                                   # another person
    _sheet(steve, [], _ms(dt.date(2026, 12, 21), 9))                # another week


def test_a_line_holds_seven_days_and_a_new_week_starts_with_last_weeks_rows(steve, task):
    sheet = _sheet(steve, [{'order_line': task['line'].pk, 'hours': [2, 3.5]},
                           {'project_id': task['pto'].pk, 'planned': [None, None, None, None, 8]}])
    first, second = sheet.config['lines']
    assert first['hours'] == [2.0, 3.5, None, None, None, None, None]
    assert second['planned'][4] == 8.0 and len(second['notes']) == 7
    following = _sheet(steve, [], _ms(dt.date(2026, 12, 22), 9))
    assert [(l['order_line'], l['project_id']) for l in following.config['lines']] == \
        [(task['line'].pk, None), (None, task['pto'].pk)]
    assert all(h is None for l in following.config['lines'] for h in l['hours'] + l['planned'])


def test_what_is_not_a_sheet_is_refused_with_its_reason(steve, task):
    pto = task['pto'].pk
    for lines, code in (([{'hours': [1]}], 'sheet_needs_work'),
                        ([{'project_id': pto, 'hours': [25]}], 'sheet_hours'),
                        ([{'project_id': pto, 'hours': [1] * 8}], 'sheet_week'),
                        ([{'project_id': pto}, {'project_id': pto}], 'sheet_line_twice')):
        with pytest.raises(Refused) as refused:
            _sheet(steve, lines)
        assert refused.value.code == code


# ── approval ──────────────────────────────────────────────────────────────────

def test_approval_writes_an_entry_for_each_day_worked_and_none_for_hours_planned(steve, task):
    sheet = _sheet(steve, [{'order_line': task['line'].pk, 'hours': [2.5, None, 0, 4],
                            'planned': [None, None, None, None, 6], 'notes': ['Site visit']},
                           {'project_id': task['pto'].pk, 'hours': [None, 8], 'is_billable': False}])
    assert TimeEntry.objects.count() == 0                            # arrays only, until approved
    result = _approve(steve, sheet)
    assert (result['entries'], result['made']) == (3, 3)
    sheet.refresh_from_db()
    assert sheet.status == 'approved' and sheet.config['approval']['by']['id'] == steve.pk
    monday, thursday = TimeEntry.objects.filter(order_line=task['line']).order_by('dt_begin')
    assert (monday.dt_begin, thursday.dt_begin) == (_ms(MONDAY), _ms(dt.date(2026, 12, 17)))
    assert (monday.hours, monday.rate, monday.amount, monday.notes) == \
        (Decimal('2.50'), Decimal('100.00'), Decimal('250.00'), 'Site visit')
    assert (monday.contact_id, monday.time_sheet_id, monday.project_id) == (steve.pk, sheet.pk, task['project'].pk)
    pto = TimeEntry.objects.get(project_id=task['pto'].pk)
    assert (pto.dt_begin, pto.hours, pto.amount) == (_ms(dt.date(2026, 12, 15)), Decimal('8.00'), Decimal('0'))


def test_a_sheet_changed_after_approval_is_open_and_approving_again_brings_entries_into_line(steve, task):
    line = task['line'].pk
    sheet = _sheet(steve, [{'order_line': line, 'hours': [2, 3]}])
    _approve(steve, sheet)
    save_record(Actor(user=steve), {'model_name': 'time_sheet', 'id': sheet.pk,
                                    'config': {'lines': [{'order_line': line, 'hours': [5, None, 1]}]}})
    sheet.refresh_from_db()
    assert sheet.status == 'open'
    result = _approve(steve, sheet)
    assert (result['made'], result['changed'], result['removed']) == (1, 1, 1)
    assert sorted((sheets.company_day(e.dt_begin).isoformat(), e.hours) for e in TimeEntry.objects.all()) == \
        [('2026-12-14', Decimal('5.00')), ('2026-12-16', Decimal('1.00'))]


def test_hours_an_invoice_has_billed_are_not_changed_by_a_sheet(steve, task):
    from apps.transactions.models import Invoice, InvoiceLine
    line = task['line'].pk
    sheet = _sheet(steve, [{'order_line': line, 'hours': [2, 3]}])
    _approve(steve, sheet)
    invoice = Invoice.objects.create(customer=task['line'].order.customer)
    billed_on = InvoiceLine.objects.create(invoice=invoice, line_number=1, quantity={'active': 2}, price={'unit': 100.0})
    monday = TimeEntry.objects.get(dt_begin=_ms(MONDAY))
    TimeEntry.objects.filter(pk=monday.pk).update(invoice_line=billed_on, status='billed')
    save_record(Actor(user=steve), {'model_name': 'time_sheet', 'id': sheet.pk,
                                    'config': {'lines': [{'order_line': line, 'hours': [9, 4]}]}})
    with pytest.raises(Refused) as refused:
        _approve(steve, sheet)
    assert refused.value.code == 'sheet_changes_billed_hours' and refused.value.details['days'][0]['entry'] == monday.pk
    # with Monday put back, Tuesday's change goes through and Monday's entry is untouched
    save_record(Actor(user=steve), {'model_name': 'time_sheet', 'id': sheet.pk,
                                    'config': {'lines': [{'order_line': line, 'hours': [2, 4]}]}})
    assert _approve(steve, sheet)['changed'] == 1
    monday.refresh_from_db()
    assert (monday.hours, monday.status) == (Decimal('2.00'), 'billed')
    # and the billed entry itself refuses a change at its own door
    with pytest.raises(Refused) as refused:
        save_record(Actor(user=steve), {'model_name': 'time_entry', 'id': monday.pk, 'hours': 5})
    assert refused.value.code == 'time_billed'


def test_a_sheet_is_approved_by_an_admin(steve, task):
    sheet = _sheet(steve, [{'project_id': task['pto'].pk, 'hours': [8]}])
    with pytest.raises(Refused) as refused:
        _approve(_person('Sam', role='sales'), sheet)
    assert refused.value.status in (403, 404)
    assert TimeEntry.objects.count() == 0


# ── the entry on its own, and the HTTP door ───────────────────────────────────

def test_an_entry_made_directly_is_priced_by_the_server_and_is_one_per_day_and_work(steve, task):
    row = {'model_name': 'time_entry', 'dt_begin': _ms(MONDAY, 9, 30), 'order_line': task['line'].pk, 'hours': 2, 'amount': 9999}
    entry = TimeEntry.objects.get(pk=save_record(Actor(user=steve), row).obj_id)
    assert (entry.contact_id, entry.rate, entry.amount, entry.purpose, entry.status) == \
        (steve.pk, Decimal('100.00'), Decimal('200.00'), 'actual', 'open')
    assert entry.dt_begin == _ms(MONDAY, 9, 30)                      # the moment work began is kept
    with pytest.raises(Refused) as refused:
        save_record(Actor(user=steve), row)
    assert refused.value.code == 'time_entry_exists'
    for fields, code in (({'hours': 2}, 'time_needs_work'), ({'project_id': task['pto'].pk, 'hours': 25}, 'time_hours'),
                         ({'project_id': task['pto'].pk, 'hours': 1, 'purpose': 'planned'}, 'time_purpose')):
        with pytest.raises(Refused) as refused:
            save_record(Actor(user=steve), {'model_name': 'time_entry', 'dt_begin': _ms(MONDAY), **fields})
        assert refused.value.code == code


def test_the_week_sheet_screen_makes_reads_fills_and_approves_a_sheet_over_http(steve, task):
    from rest_framework.test import APIClient
    travis = _person('Travis')
    client = APIClient(); client.force_authenticate(user=steve)
    made = client.post('/wcapi/time_sheet/', {'dt_begin': _ms(MONDAY, 12), 'contact': travis.pk}, format='json')
    assert made.status_code in (200, 201), made.content
    sheet = TimeSheet.objects.get()
    assert sheet.contact_id == travis.pk                             # the person named, not the one typing
    saved = client.put(f'/wcapi/time_sheet/{sheet.pk}/', {'config': {'lines': [
        {'order_line': task['line'].pk, 'hours': [1.5], 'planned': [None, 4]}]}}, format='json')
    assert saved.status_code == 200, saved.content
    noon = _ms(MONDAY, 12)
    listed = client.get('/wcapi/time_sheet/', {'contact_id': travis.pk, 'dt_begin__gte': noon - 26 * 3600000,
                                               'dt_begin__lte': noon + 14 * 3600000})
    rows = listed.json()['data']['results']
    assert len(rows) == 1 and rows[0]['config']['lines'][0]['hours'][0] == 1.5
    done = client.post(f'/wcapi/time_sheet/{sheet.pk}/approve/', {}, format='json')
    assert done.status_code == 200, done.content
    entry = TimeEntry.objects.get()
    assert (entry.contact_id, entry.hours, entry.amount) == (travis.pk, Decimal('1.50'), Decimal('150.00'))


def test_the_model_definitions_list_their_purposes_and_statuses():
    from apps.core.services.field_behaviors import SEED_PURPOSES, SEED_STATUSES
    from apps.transactions.models.time_entry import PURPOSES
    assert {p['value'] for p in SEED_PURPOSES['time_entry']} == set(PURPOSES)
    assert {s['value'] for s in SEED_STATUSES['time_sheet']} == {'open', 'approved'}
    assert {s['value'] for s in SEED_STATUSES['time_entry']} == {'open', 'billed'}


# ── the action clock ──────────────────────────────────────────────────────────

def _action(person, project, spans, billable=None):
    """An action with a person's clock spans: (day, hour in, hours, percent active); 0 hours is running."""
    from apps.core.models import Action
    made = save_record(Actor(user=person), {'model_name': 'action', 'action': 'Survey the creek'})
    save_record(Actor(user=person), {'model_name': 'action', 'id': made.obj_id, 'project_id': project.pk,
                                     **({'config': {'billable': billable}} if billable else {})})
    action = Action.objects.get(pk=made.obj_id)
    entries = [{'id': uuid.uuid4().hex, 'who': person.pk, 'dt_in': _ms(day, hour, 0),
                'dt_out': _ms(day, hour, 0) + int(hours * 3600000) if hours else None, 'percent_active': share}
               for day, hour, hours, share in spans]
    # written as stored, so a test may use days to come; the clock's own commands are tested in test_action_clock.py
    action.config = {**(action.config or {}), 'times': {'entries': entries}}
    action.save(update_fields=['config'])
    return action


def test_hours_approved_on_an_action_take_its_project_and_rate(steve, task):
    action = _action(steve, task['project'], [(MONDAY, 9, 2, 100)], billable={'ida': task['order'].ida, 'rate': 80})
    sheet = _sheet(steve, [{'action_id': action.pk, 'hours': [2.5]}])
    _approve(steve, sheet)
    entry = TimeEntry.objects.get(action_id=action.pk)
    assert (entry.project_id, entry.rate, entry.amount) == (task['project'].pk, Decimal('80.00'), Decimal('200.00'))
    # approving again changes nothing: the sheet's line and the entry are the same work
    assert _approve(steve, _sheet_again(sheet))['made'] == 0


def test_an_action_bills_to_an_order_and_shows_that_orders_customer(steve, task):
    order, line = task['order'], task['line']
    bill = _action(steve, task['project'], [], billable={'model_name': 'order', 'ida': order.ida.upper()}).config['billable']
    assert (bill['record_id'], bill['ida'], bill['customer_id'], bill['company'], bill['attention'], bill['is_billable']) == (
        order.pk, order.ida, order.customer_id, 'Time Buyer', 'Pat Buyer', True)
    # a line of the order is offered, not required: one gives the rate
    assert bill['order_line'] is None
    bill = _action(steve, task['project'], [], billable={'ida': order.ida, 'order_line': line.pk}).config['billable']
    assert (bill['order_line'], bill['rate']) == (line.pk, 100.0)
    # what is not an order, or not its line, is refused with the reason
    for billable, code in (({'ida': 'no-such-so'}, 'bill_order_not_found'),
                           ({'model_name': 'invoice', 'ida': order.ida}, 'bill_model'),
                           ({'ida': order.ida, 'order_line': line.pk + 999}, 'bill_line_not_on_order')):
        with pytest.raises(Refused) as refusal:
            _action(steve, task['project'], [], billable=billable)
        assert refusal.value.code == code


def test_time_on_an_action_with_no_order_is_billable_as_the_person_says(steve, task):
    """Bill, 2026-12-19: time may go straight on an invoice, and billable is the person's decision."""
    for n, said in enumerate((True, False)):
        action = _action(steve, task['project'], [], billable={'is_billable': said, 'rate': 80})
        assert action.config['billable']['is_billable'] is said
        made = save_record(Actor(user=steve), {'model_name': 'time_entry', 'action_id': action.pk, 'hours': 2.5,
                                               'dt_begin': _ms(MONDAY + dt.timedelta(days=n))})
        entry = TimeEntry.objects.get(pk=made.obj_id)
        assert (entry.is_billable, entry.amount) == (said, Decimal('200.00') if said else Decimal('0'))


# ── clock time put on the week sheet ──────────────────────────────────────────

def _spans(person, sheet):
    return run_command(Actor(user=person), 'spans', 'time_sheet', sheet.pk, {})


def test_clock_time_is_pending_until_it_is_put_on_a_row_and_can_be_taken_back(steve, task):
    from apps.core.models import Action
    action = _action(steve, task['project'], [(MONDAY, 9, 2, 100), (MONDAY + dt.timedelta(days=2), 13, 1.6, 100),
                                               (MONDAY - dt.timedelta(days=7), 9, 1, 100), (MONDAY, 15, 0, 100)])
    sheet = _sheet(steve, [{'order_line': task['line'].pk, 'hours': [1]}])
    found = _spans(steve, sheet)
    # this week's finished spans, hours to the quarter; last week's is counted, the running one is not
    assert [(r['day'], r['hours']) for r in found['pending']] == [(0, 2.0), (2, 1.5)]
    assert (found['linked'], [(w['hours'], w['week'] < sheet.dt_begin) for w in found['other_weeks']]) == ([], [(1.0, True)])
    chosen = [{'action_id': action.pk, 'id': r['id']} for r in found['pending']]
    me = Actor(user=steve)
    run_command(me, 'link', 'time_sheet', sheet.pk, {'spans': chosen, 'line': {'order_line': task['line'].pk}})
    sheet.refresh_from_db(); action.refresh_from_db()
    assert sheet.config['lines'][0]['hours'][:3] == [3.0, None, 1.5]
    found = _spans(steve, sheet)
    assert (found['pending'], len(found['linked'])) == ([], 2)
    assert found['linked'][0]['linked'] == {'time_sheet': sheet.pk, 'day': 0, 'hours': 2.0,
                                            'order_line': task['line'].pk, 'project_id': None, 'item_id': None}
    # the two records list each other
    assert [r['id'] for r in sheet.refs['links']['action']] == [action.pk]
    assert [r['id'] for r in action.refs['links']['time_sheet']] == [sheet.pk]
    # a span is counted once, and a form that saves the action does not undo the link
    with pytest.raises(Refused) as refusal:
        run_command(me, 'link', 'time_sheet', sheet.pk, {'spans': chosen[:1], 'line': {'project_id': task['pto'].pk}})
    assert refusal.value.code == 'span_already_linked'
    stale = [{k: v for k, v in s.items() if k != 'linked'} for s in action.config['times']['entries']]
    save_record(me, {'model_name': 'action', 'id': action.pk, 'config': {'times': {'entries': stale}}})
    assert len(_spans(steve, sheet)['linked']) == 2
    # taken back: the hours come off the row, and the last one off takes the cross link with it
    run_command(me, 'unlink', 'time_sheet', sheet.pk, {'spans': chosen})
    sheet.refresh_from_db(); action.refresh_from_db()
    assert sheet.config['lines'][0]['hours'][:3] == [1.0, None, None]
    assert (sheet.refs['links']['action'], action.refs['links']['time_sheet']) == ([], [])
    assert len(_spans(steve, sheet)['pending']) == 2
    # dismissed: accounted for with no hours on any row, and it can be taken back
    run_command(me, 'dismiss', 'time_sheet', sheet.pk, {'spans': chosen[1:]})
    sheet.refresh_from_db()
    found = _spans(steve, sheet)
    assert (len(found['pending']), [r['linked']['dismissed'] for r in found['linked']]) == (1, [True])
    assert sheet.config['lines'][0]['hours'][:3] == [1.0, None, None]
    run_command(me, 'unlink', 'time_sheet', sheet.pk, {'spans': chosen[1:]})
    assert len(_spans(steve, sheet)['pending']) == 2
    # a row that is not on the sheet yet is made; time in another week is sent to that week
    run_command(me, 'link', 'time_sheet', sheet.pk, {'spans': chosen[:1], 'line': {'project_id': task['pto'].pk}})
    sheet.refresh_from_db()
    assert [(l['project_id'], l['is_billable'], l['hours'][0]) for l in sheet.config['lines'][1:]] == [(task['pto'].pk, True, 2.0)]
    old = next(s for s in Action.objects.get(pk=action.pk).config['times']['entries']
               if s.get('dt_out') and s['dt_in'] < sheet.dt_begin)
    with pytest.raises(Refused) as refusal:
        run_command(me, 'link', 'time_sheet', sheet.pk, {'spans': [{'action_id': action.pk, 'id': old['id']}],
                                                         'line': {'project_id': task['pto'].pk}})
    assert refusal.value.code == 'span_other_week'


def test_the_company_says_how_clock_time_becomes_hours(monkeypatch):
    from apps.transactions.services import time_spans
    said = {}
    monkeypatch.setattr('apps.core.services.company_profile.company_config', lambda section: said if section == 'time' else {})
    span = {'dt_in': 1000, 'dt_out': 1000 + int(1.6 * 3600000), 'percent_active': 50}
    assert time_spans.span_hours(span) == 0.75                   # half of 1.6 hours, to the quarter
    assert time_spans.span_hours({**span, 'dt_out': 1000 + 5 * 60000}) == 0.25    # never less than one step
    said.update(percent_active=False)
    assert time_spans.span_hours(span) == 1.5
    said.update(round_minutes=6)
    assert time_spans.span_hours(span) == 1.6
    said.update(round_minutes=0, percent_active=True)
    assert time_spans.span_hours(span) == 0.8
    assert time_spans.span_hours({**span, 'percent_active': 0}) == 0.0


def test_on_command_clock_time_goes_to_the_order_line_its_action_names(steve, task):
    order, line = task['order'], task['line']
    billed = _action(steve, task['project'], [(MONDAY, 9, 2, 100)], billable={'ida': order.ida, 'order_line': line.pk})
    one_line = _action(steve, task['project'], [(MONDAY, 12, 1, 100)], billable={'ida': order.ida})
    no_order = _action(steve, task['project'], [(MONDAY, 14, 1, 100)])
    sheet = _sheet(steve, [{'project_id': task['pto'].pk, 'hours': [None]}])
    result = run_command(Actor(user=steve), 'transfer', 'time_sheet', sheet.pk, {})
    assert (result['linked'], result['pending']) == (2, 1)       # the order's only line stands for the order
    sheet.refresh_from_db()
    row = next(l for l in sheet.config['lines'] if l['order_line'] == line.pk)
    assert (row['hours'][0], row['is_billable']) == (3.0, True)
    assert [r['action_id'] for r in _spans(steve, sheet)['pending']] == [no_order.pk]
    assert {r['id'] for r in sheet.refs['links']['action']} == {billed.pk, one_line.pk}
    # with a second line on the order and none named, the time waits for a person to place it
    OrderLine.objects.create(order=order, line_number=2, quantity={'active': 5}, price={'unit': 50.0})
    later = _action(steve, task['project'], [(MONDAY + dt.timedelta(days=1), 9, 1, 100)], billable={'ida': order.ida})
    result = run_command(Actor(user=steve), 'transfer', 'time_sheet', sheet.pk, {})
    assert (result['linked'], result['pending']) == (0, 2)
    assert later.pk in [r['action_id'] for r in _spans(steve, sheet)['pending']]


def test_one_span_too_long_for_its_day_does_not_hold_back_the_rest(steve, task):
    order, line = task['order'], task['line']
    bill = {'ida': order.ida, 'order_line': line.pk}
    _action(steve, task['project'], [(MONDAY, 8, 2, 100), (MONDAY + dt.timedelta(days=1), 8, 3, 100)], billable=bill)
    forgotten = _action(steve, task['project'], [(MONDAY, 9, 23, 100)], billable=bill)
    sheet = _sheet(steve, [{'order_line': line.pk, 'hours': [1]}])
    result = run_command(Actor(user=steve), 'transfer', 'time_sheet', sheet.pk, {})
    assert (result['linked'], result['pending']) == (2, 1)
    assert [(r['action_id'], r['hours']) for r in result['too_long']] == [(forgotten.pk, 23.0)]
    sheet.refresh_from_db()
    assert sheet.config['lines'][0]['hours'][:2] == [3.0, 3.0]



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


def _invoice(person, order, **body):
    from apps.transactions.models import Invoice
    made = run_command(Actor(user=person), 'to_invoice', 'order', order.pk, body)
    return Invoice.objects.get(pk=made['invoice_id']), made['messages']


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


def test_an_order_bills_its_approved_hours_once(steve, hours_order):
    line = hours_order.lines.get()
    sheet = _sheet(steve, [{'order_line': line.pk, 'hours': [6, 1.5]}])
    with pytest.raises(Refused) as refused:                     # worked, and nobody has approved it
        _invoice(steve, hours_order)
    assert refused.value.code == 'nothing_approved' and '7.5 hours are on sheets not approved' in refused.value.message
    _approve(steve, sheet)
    invoice, messages = _invoice(steve, hours_order)
    billed = invoice.lines.get()
    assert (billed.quantity['active'], billed.totals['amount'], billed.totals['cost']) == (7.5, 1125.0, 450.0)
    assert '7.5 approved hours invoiced' in messages[0]
    assert set(TimeEntry.objects.values_list('status', 'invoice_line_id')) == {('billed', billed.pk)}
    line.refresh_from_db()
    assert line.quantity['remaining'] == 32.5
    with pytest.raises(Refused) as refused:
        _invoice(steve, hours_order)                            # the same week is not billed twice
    assert refused.value.code == 'nothing_approved'
    # next week bills only its own hours
    _approve(steve, _sheet(steve, [{'order_line': line.pk, 'hours': [2]}], moment=_ms(MONDAY + dt.timedelta(days=7), 12)))
    assert _invoice(steve, hours_order)[0].lines.get().quantity['active'] == 2
    # deleting the first invoice opens its hours again
    from apps.core.services.delete import delete_record
    delete_record(Actor(user=steve), 'invoice', invoice.pk)
    assert sorted(TimeEntry.objects.values_list('hours', 'status')) == [
        (Decimal('1.50'), 'open'), (Decimal('2.00'), 'billed'), (Decimal('6.00'), 'open')]
    assert _invoice(steve, hours_order)[0].lines.get().quantity['active'] == 7.5


def test_approved_hours_beyond_the_order_wait_and_are_said(steve, hours_order):
    line = hours_order.lines.get()
    days = [10, 10, 10, 8, 6]
    _approve(steve, _sheet(steve, [{'order_line': line.pk, 'hours': days}]))
    invoice, messages = _invoice(steve, hours_order)
    assert invoice.lines.get().quantity['active'] == 38         # whole days, oldest first, within the 40
    assert '6 approved hours are beyond the 40 left' in messages[0]
    assert TimeEntry.objects.get(status='open').hours == 6


def test_naming_a_line_without_a_quantity_bills_its_approved_hours(steve, hours_order):
    line = hours_order.lines.get()
    _approve(steve, _sheet(steve, [{'order_line': line.pk, 'hours': [4, 3]}]))
    invoice, _messages = _invoice(steve, hours_order, lines=[{'line_id': line.pk}])
    assert invoice.lines.get().quantity['active'] == 7
    assert TimeEntry.objects.filter(status='billed').count() == 2


def test_an_invoice_of_hours_posts_its_revenue_and_its_labor_cost(steve, hours_order, chart_of_accounts):
    from apps.accounts.models import GlJournal
    _approve(steve, _sheet(steve, [{'order_line': hours_order.lines.get().pk, 'hours': [6, 1.5]}]))
    invoice, _messages = _invoice(steve, hours_order)
    run_command(Actor(user=steve), 'journalize', 'invoice', invoice.pk, {})
    posted = {(j.account, j.debit or 0, j.credit or 0)
              for j in GlJournal.objects.filter(source_model='invoice', source_id=invoice.pk)}
    assert posted == {('1100-accounts_receivable', 1125.0, 0), ('4000-sales_revenue', 0, 1125.0),
                      ('5000-cost_of_goods_sold', 450.0, 0), ('2160-labor_applied', 0, 450.0)}


def _sheet_again(sheet):
    sheet.refresh_from_db()
    sheet.status = 'open'
    sheet.save(update_fields=['status'])
    return sheet


# ── time items: holiday, PTO, training ────────────────────────────────────────

def _item(name, purpose, rate=0):
    from apps.products.models import Item
    return Item.objects.create(name=name, sku=f'SVC-{name.upper()}-{uuid.uuid4().hex[:6]}', kind='service',
                               purpose=purpose, uom='HR', price={'base': rate})


def _unbilled_item(name):
    item = _item(name, 'time-tracking')
    item.config = {**(item.config or {}), 'service': {'billing': {'is_billable': False}}}
    item.save(update_fields=['config'])
    return item


def test_the_item_guesses_whether_time_is_billed_and_the_person_decides(steve, task):
    """Bill, 2026-12-19: "generally not billable" is the item's; "users will have decision authority"."""
    pto, senior, bare = _unbilled_item('PTO'), _item('Senior', 'time-tracking', 175), _item('Bare', 'time-tracking')
    bare.price = {}
    bare.save(update_fields=['price'])
    sheet = _sheet(steve, [{'item_id': pto.pk, 'hours': [8]},
                           {'item_id': senior.pk, 'project_id': task['project'].pk, 'hours': [None, 2]},
                           {'item_id': bare.pk, 'hours': [None, None, 1]}])
    assert [l['is_billable'] for l in sheet.config['lines']] == [False, True, True]
    assert _approve(steve, sheet)['made'] == 3
    off, billed, free = TimeEntry.objects.order_by('dt_begin')
    assert (off.is_billable, off.amount, free.rate) == (False, Decimal('0'), Decimal('0'))
    assert (billed.item_id, billed.project_id, billed.rate, billed.amount) == \
        (senior.pk, task['project'].pk, Decimal('175.00'), Decimal('350.00'))
    assert _approve(steve, _sheet_again(sheet))['made'] == 0
    # the person says otherwise: it stands through the save, the approval and the next week
    lines = TimeSheet.objects.get(pk=sheet.pk).config['lines']
    lines[0]['is_billable'], lines[1]['is_billable'] = True, False
    save_record(Actor(user=steve), {'model_name': 'time_sheet', 'id': sheet.pk, 'config': {'lines': lines}})
    _approve(steve, sheet)
    assert list(TimeEntry.objects.order_by('dt_begin').values_list('is_billable', flat=True)) == [True, False, True]
    following = _sheet(steve, [], _ms(dt.date(2026, 12, 21), 12))
    assert [l['is_billable'] for l in following.config['lines']] == [True, False, True]
    # the same item twice is one row; an item that does not exist is refused
    with pytest.raises(Refused) as twice:
        _sheet(steve, [{'item_id': pto.pk}, {'item_id': pto.pk}], _ms(dt.date(2026, 12, 28), 12))
    assert twice.value.code == 'sheet_line_twice'
    with pytest.raises(Refused) as gone:
        _sheet(steve, [{'item_id': 987654321}], _ms(dt.date(2026, 12, 28), 12))
    assert gone.value.code == 'sheet_item_not_found'


def test_a_new_week_starts_with_the_rows_the_person_keeps(steve, task):
    """Bill, 2026-12-19 (Q397): lines marked to be seen each week, saved in contact.config."""
    pto, senior = _unbilled_item('PTO'), _item('Senior', 'time-tracking', 175)
    _sheet(steve, [{'item_id': pto.pk, 'is_billable': True, 'hours': [1]}, {'order_line': task['line'].pk, 'hours': [2]}])
    steve.config = {**(steve.config or {}), 'ui': {'timesheet': {'rows': [
        {'item_id': pto.pk}, {'item_id': senior.pk, 'project_id': task['project'].pk}, {'item_id': pto.pk},
        {'item_id': 987654321}, {'order_line': 987654321}, 'noise']}}}
    steve.save(update_fields=['config'])
    sheet = _sheet(steve, [], _ms(dt.date(2026, 12, 21), 12))
    assert [(l['item_id'], l['project_id'], l['is_billable'], l['hours'][0]) for l in sheet.config['lines']] == [
        (pto.pk, None, True, None), (senior.pk, task['project'].pk, True, None)]


# ── hours straight on an invoice ──────────────────────────────────────────────

@pytest.fixture
def direct(steve, task):
    """An approved week of hours with no order: two people's work on one item, one on a project alone."""
    from apps.transactions.models import Invoice
    senior = _item('Senior', 'time-tracking', 175)
    senior.price = {'base': 175, 'wholesale': 140}
    senior.cost = {'standard': 60}
    senior.save(update_fields=['price', 'cost'])
    sheet = _sheet(steve, [{'item_id': senior.pk, 'project_id': task['project'].pk, 'hours': [2, 3]},
                           {'project_id': task['pto'].pk, 'hours': [None, None, 1.5]}])
    _approve(steve, sheet)
    buyer = task['order'].customer
    made = save_record(Actor(user=steve), {'model_name': 'invoice', 'customer_id': buyer.pk, 'terms': 'N30', 'attention': 'Pat'})
    ids = {e.dt_begin: e.pk for e in TimeEntry.objects.all()}
    return {'senior': senior, 'sheet': sheet, 'invoice': Invoice.objects.get(pk=made.obj_id), 'ids': [ids[k] for k in sorted(ids)]}


def _add(person, invoice, entries, **body):
    return run_command(Actor(user=person), 'add_time', 'invoice', invoice.pk, {'entries': entries, **body})


def _why_not(*args, **body):
    with pytest.raises(Refused) as refusal:
        _add(*args, **body)
    return refusal.value.code


def test_approved_hours_with_no_order_go_straight_on_an_invoice_once(steve, task, direct, chart_of_accounts):
    from apps.accounts.models import GlJournal
    invoice, ids, senior = direct['invoice'], direct['ids'], direct['senior']
    waiting = run_command(Actor(user=steve), 'time_waiting', 'invoice', invoice.pk, {})['entries']
    assert [(w['id'], w['hours'], w['project'], w['person']) for w in waiting] == [
        (ids[0], 2.0, 'Creek work', 'Steve'), (ids[1], 3.0, 'Creek work', 'Steve'), (ids[2], 1.5, 'PTO', 'Steve')]
    assert _why_not(steve, invoice, ids) == 'time_needs_item'
    done = _add(steve, invoice, ids, item=senior.pk)
    line = invoice.lines.get()
    assert (done['hours'], done['entries'], done['lines']) == (6.5, 3, [line.pk])
    assert (line.quantity['active'], line.totals['amount'], line.totals['cost']) == (6.5, 1137.5, 390.0)
    assert set(TimeEntry.objects.values_list('status', 'invoice_line_id')) == {('billed', line.pk)}
    assert run_command(Actor(user=steve), 'time_waiting', 'invoice', invoice.pk, {})['entries'] == []
    # another invoice cannot take them; taking the line off opens them again
    assert _why_not(steve, invoice, ids[:1]) == 'time_already_billed'
    save_record(Actor(user=steve), {'model_name': 'invoice', 'id': invoice.pk, 'lines': [{'id': line.pk, '_delete': True}]})
    assert set(TimeEntry.objects.values_list('status', 'invoice_line_id')) == {('open', None)}
    _add(steve, invoice, ids[:2])
    run_command(Actor(user=steve), 'journalize', 'invoice', invoice.pk, {})
    posted = {(j.account, j.debit or 0, j.credit or 0)
              for j in GlJournal.objects.filter(source_model='invoice', source_id=invoice.pk)}
    assert {('5000-cost_of_goods_sold', 300.0, 0), ('2160-labor_applied', 0, 300.0)} <= posted
    with pytest.raises(Refused):                                # journalized: it takes no more
        _add(steve, invoice, ids[2:], item=senior.pk)
    assert TimeEntry.objects.get(pk=ids[2]).invoice_line_id is None


def test_hours_on_an_invoice_are_at_the_customers_price(steve, direct):
    from apps.transactions.models import Invoice
    Invoice.objects.filter(pk=direct['invoice'].pk).update(price_level='wholesale')
    _add(steve, direct['invoice'], direct['ids'][:2])
    assert direct['invoice'].lines.get().price['unit'] == 140.0


def test_hours_an_invoice_may_not_take_are_refused_with_the_reason(steve, task, direct):
    invoice, ids, sheet = direct['invoice'], direct['ids'], direct['sheet']
    assert _why_not(steve, invoice, []) == 'time_entries_needed'
    assert _why_not(steve, invoice, [987654321]) == 'time_entry_not_found'
    on_order = save_record(Actor(user=steve), {'model_name': 'time_entry', 'order_line': task['line'].pk, 'hours': 1,
                                               'dt_begin': _ms(MONDAY)}).obj_id
    assert _why_not(steve, invoice, [on_order]) == 'time_on_an_order'
    # a sheet changed after approval is open again, and its hours wait for approval
    sheet.refresh_from_db()
    lines = sheet.config['lines']
    lines[0]['hours'][0] = 4
    save_record(Actor(user=steve), {'model_name': 'time_sheet', 'id': sheet.pk, 'config': {'lines': lines}})
    assert _why_not(steve, invoice, ids[:1]) == 'time_not_approved'
    assert run_command(Actor(user=steve), 'time_waiting', 'invoice', invoice.pk, {})['entries'] == []
    lines[0]['is_billable'] = False
    save_record(Actor(user=steve), {'model_name': 'time_sheet', 'id': sheet.pk, 'config': {'lines': lines}})
    _approve(steve, sheet)
    assert _why_not(steve, invoice, ids[:1]) == 'time_not_billable'
    assert not invoice.lines.exists()


def test_an_order_waits_for_a_sheet_that_was_opened_again(steve, hours_order):
    line = hours_order.lines.get()
    sheet = _sheet(steve, [{'order_line': line.pk, 'hours': [6]}])
    _approve(steve, sheet)
    save_record(Actor(user=steve), {'model_name': 'time_sheet', 'id': sheet.pk,
                                    'config': {'lines': [{'order_line': line.pk, 'hours': [5]}]}})
    with pytest.raises(Refused) as refused:
        _invoice(steve, hours_order)
    assert refused.value.code == 'nothing_approved'


def test_the_stored_values_are_converted():
    """transactions/0067, on data as it stood on 2026-12-19."""
    import importlib
    from apps.core.models import Action
    from apps.products.models import Item
    change = importlib.import_module('apps.transactions.migrations.0067_time_tracking_values')
    pto, hvac = _item('PTO', 'time-tracking'), _item('HVAC', 'time-tracking', 130)
    Item.objects.filter(pk=pto.pk).update(config={'service': {'skill_category': 'time_capture', 'activity': 'pto', 'billing': {'rate': 0}}})
    Item.objects.filter(pk=hvac.pk).update(config={'service': {'skill_category': 'hvac_technician', 'activity': 'call_out', 'billing': {'rate': 130}}})
    ann, bob = _person('Ann'), _person('Bob')
    action = Action.objects.create(action={'en': 'Old clock'}, assigned_to=[{'id': ann.pk}, {'id': bob.pk}], config={
        'billable': {'skill_category': 'general_labor'}, 'times': {'entries': [{'id': 'a', 'dt_in': 1}, {'id': 'b', 'who': bob.pk, 'dt_in': 2}]}})
    Contact.objects.filter(pk=ann.pk).update(config={'ui': {'timesheet': {'items': [pto.pk]}, 'theme': {'active': 'dark'}}})
    from django.apps import apps as live
    for _twice in range(2):
        change.forward(live, None)
    pto.refresh_from_db(); hvac.refresh_from_db(); action.refresh_from_db(); ann.refresh_from_db()
    assert pto.config['service'] == {'activity': 'pto', 'billing': {'rate': 0, 'is_billable': False}}
    assert hvac.config['service'] == {'skill_category': 'hvac-technician', 'activity': 'call-out', 'billing': {'rate': 130, 'is_billable': True}}
    assert action.config['billable']['skill_category'] == 'general-labor'
    assert [s['who'] for s in action.config['times']['entries']] == [ann.pk, bob.pk]
    assert ann.config['ui'] == {'timesheet': {'rows': [{'item_id': pto.pk}]}, 'theme': {'active': 'dark'}}


def test_the_seed_makes_the_five_items_generally_not_billed_and_lists_the_purpose():
    from django.core.management import call_command
    from apps.core.services import select_lists
    from apps.products.models import Item
    call_command('seed_model_definitions', model='item', verbosity=0)
    call_command('seed_time_billing_items', unbilled_only=True, verbosity=0)
    assert set(Item.objects.filter(purpose='time-tracking').values_list('ida', flat=True)) == \
        {'SVC-HOLIDAY', 'SVC-PTO', 'SVC-TRAINING', 'SVC-PROMO', 'SVC-ADMIN'}
    assert select_lists.unlisted('item', {'purpose': 'time-tracking'}) == {}
    assert {i.config['service']['billing']['is_billable'] for i in Item.objects.filter(purpose='time-tracking')} == {False}
    assert not any('skill_category' in i.config['service'] for i in Item.objects.filter(purpose='time-tracking'))


def test_a_time_tracking_item_never_holds_stock():
    """Bill, 2026-12-17: "all time-tracking purpose should be non-stocking"."""
    from apps.products.models import Item
    admin = Actor(user=_person('Ana'))
    made = save_record(admin, {'ida': f'SVC-{uuid.uuid4().hex[:6]}', 'name': 'Survey', 'kind': 'service',
                               'purpose': 'time-tracking'}, model_key='item').obj
    assert Item.objects.get(pk=made.pk).is_not_tracked
    off = save_record(admin, {'id': made.pk, 'flags': {'not_tracked': False}}, model_key='item')
    assert Item.objects.get(pk=made.pk).is_not_tracked
    assert any('holds no stock' in m for m in off.messages)
    part = save_record(admin, {'ida': f'P-{uuid.uuid4().hex[:6]}', 'name': 'Bolt'}, model_key='item').obj
    assert not Item.objects.get(pk=part.pk).is_not_tracked
