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
    """An action saved by a person with clock spans: (day, hour in, hours, percent active)."""
    entries = [{'id': uuid.uuid4().hex, 'dt_in': _ms(day, hour, 0),
                **({'dt_out': _ms(day, hour, 0) + int(hours * 3600000)} if hours else {}),
                'percent_active': share}
               for day, hour, hours, share in spans]
    config = {'times': {'entries': entries}, **({'billable': billable} if billable else {})}
    made = save_record(Actor(user=person), {'model_name': 'action', 'action': 'Survey the creek'})
    save_record(Actor(user=person), {'model_name': 'action', 'id': made.obj_id, 'project_id': project.pk, 'config': config})
    from apps.core.models import Action
    return Action.objects.get(pk=made.obj_id)


def test_a_clock_span_that_names_no_one_is_the_person_who_saved_it(steve, task):
    action = _action(steve, task['project'], [(MONDAY, 9, 2, 100)])
    assert [s['who'] for s in action.config['times']['entries']] == [steve.pk]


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


def test_time_on_an_action_with_no_order_is_tracked_and_not_billed(steve, task):
    action = _action(steve, task['project'], [(MONDAY, 9, 2, 100)], billable={'is_billable': True, 'rate': 80,
                                                                              'customer_id': 5, 'company': 'Typed In'})
    assert action.config['billable']['is_billable'] is False
    _approve(steve, _sheet(steve, [{'action_id': action.pk, 'hours': [2.5]}]))
    entry = TimeEntry.objects.get(action_id=action.pk)
    assert (entry.hours, entry.is_billable, entry.amount) == (Decimal('2.50'), False, Decimal('0'))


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


def test_time_on_an_item_with_no_price_is_recorded_and_never_billed(steve, task):
    pto, senior = _item('PTO', 'time-tracking'), _item('Senior', 'time-tracking', 175)
    sheet = _sheet(steve, [{'item_id': pto.pk, 'is_billable': True, 'hours': [8]},
                           {'item_id': senior.pk, 'project_id': task['project'].pk, 'hours': [None, 2]}])
    assert [l['is_billable'] for l in sheet.config['lines']] == [False, True]
    assert _approve(steve, sheet)['made'] == 2
    off, billed = TimeEntry.objects.order_by('dt_begin')
    assert (off.item_id, off.is_billable, off.amount) == (pto.pk, False, Decimal('0'))
    assert (billed.item_id, billed.project_id, billed.rate, billed.amount) == \
        (senior.pk, task['project'].pk, Decimal('175.00'), Decimal('350.00'))
    assert _approve(steve, _sheet_again(sheet))['made'] == 0
    # the same item twice is one row; an item that does not exist is refused
    with pytest.raises(Refused) as twice:
        _sheet(steve, [{'item_id': pto.pk}, {'item_id': pto.pk}], _ms(dt.date(2026, 12, 21), 12))
    assert twice.value.code == 'sheet_line_twice'
    with pytest.raises(Refused) as gone:
        _sheet(steve, [{'item_id': 987654321}], _ms(dt.date(2026, 12, 21), 12))
    assert gone.value.code == 'sheet_item_not_found'


def test_the_seed_makes_the_five_administrative_items_and_lists_the_purpose():
    from django.core.management import call_command
    from apps.core.services import select_lists
    from apps.products.models import Item
    call_command('seed_model_definitions', model='item', verbosity=0)
    call_command('seed_time_billing_items', capture_only=True, verbosity=0)
    assert set(Item.objects.filter(purpose='time-tracking').values_list('ida', flat=True)) == \
        {'SVC-HOLIDAY', 'SVC-PTO', 'SVC-TRAINING', 'SVC-PROMO', 'SVC-ADMIN'}
    assert select_lists.unlisted('item', {'purpose': 'time-tracking'}) == {}
