"""Time: a person's week of lines, the week read, and approval per entry (Bill, 2026-12-21, revision 6)."""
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



def _entry(person, sheet, line, day, hours, **more):
    row = {'model_name': 'time_entry', 'contact': sheet.contact_id, 'time_sheet': sheet.pk, 'line_key': line['key'],
           'dt_begin': _ms(MONDAY + dt.timedelta(days=day), 12), 'hours': hours,
           **{('item' if k == 'item_id' else k): line[k] for k in sheets.ON_ENTRY if line[k] is not None}, **more}
    return TimeEntry.objects.get(pk=save_record(Actor(user=person), row).obj_id)


def _clock(person, action, begin, end=None):
    entry = save_record(Actor.system(source='command'), {'model_name': 'time_entry', 'dt_begin': begin},
                        server_set={'source': 'clock', 'action_id': action.pk, 'contact_id': person.pk,
                                    **({'dt_end': end} if end else {})}).obj
    return TimeEntry.objects.get(pk=entry.pk)


def _approve(person, sheet, **body):
    return run_command(Actor(user=person), 'approve', 'time_sheet', sheet.pk, body)


def _week(person, sheet):
    return run_command(Actor(user=person), 'week', 'time_sheet', sheet.pk, {})


def _refused(code, fn, *a, **k):
    with pytest.raises(Refused) as refused:
        fn(*a, **k)
    assert refused.value.code == code, refused.value
    return refused.value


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
    refused = _refused('sheet_exists', _sheet, steve, [], _ms(dt.date(2026, 12, 18), 9))
    assert refused.details['id'] == first.pk
    _sheet(_person('Travis'), [])                                   # another person
    _sheet(steve, [], _ms(dt.date(2026, 12, 21), 9))                # another week


# ── lines ─────────────────────────────────────────────────────────────────────

def test_a_line_names_work_one_destination_and_a_week_planned(steve, task):
    sheet = _sheet(steve, [{'project_id': task['project'].pk, 'order_line': task['line'].pk, 'planned': [None, 4]},
                           {'project_id': task['project'].pk, 'customer_id': task['order'].customer_id},
                           {'project_id': task['pto'].pk, 'is_kept': True}])
    first, second, third = sheet.config['lines']
    assert set(first) == set(sheets.LINE) and len({first['key'], second['key'], third['key']}) == 3
    assert first['planned'] == [None, 4.0, None, None, None, None, None]
    assert (second['customer_id'], second['order_line'], third['is_kept']) == (task['order'].customer_id, None, True)
    # the same work twice is two lines, each going somewhere else; keys stay as saved
    again = save_record(Actor(user=steve), {'model_name': 'time_sheet', 'id': sheet.pk, 'config': {
        'lines': sheet.config['lines'] + [{'project_id': task['project'].pk}]}}).obj
    assert [l['key'] for l in again.config['lines'][:3]] == [first['key'], second['key'], third['key']]


def test_what_is_not_a_line_is_refused_with_its_reason(steve, task):
    pto, line, customer = task['pto'].pk, task['line'].pk, task['order'].customer_id
    for lines, code in (([{'planned': [1]}], 'sheet_needs_work'),
                        ([{'project_id': pto, 'planned': [25]}], 'sheet_hours'),
                        ([{'project_id': pto, 'planned': [1] * 8}], 'sheet_week'),
                        ([{'project_id': pto, 'order_line': line, 'customer_id': customer}], 'time_one_destination'),
                        ([{'project_id': pto, 'invoice_id': 98765432}], 'time_destination_not_found'),
                        ([{'project_id': pto, 'key': 'a'}, {'project_id': pto, 'key': 'a'}], 'sheet_line_key_twice')):
        TimeSheet.objects.all().delete()
        _refused(code, _sheet, steve, lines)


def test_a_new_week_starts_with_the_kept_lines_or_else_all_of_last_week(steve, task):
    pto, line = task['pto'].pk, task['line'].pk
    _sheet(steve, [{'project_id': pto, 'planned': [8]}, {'order_line': line, 'project_id': task['project'].pk}])
    following = _sheet(steve, [], _ms(dt.date(2026, 12, 21), 12))
    assert [(l['project_id'], l['order_line']) for l in following.config['lines']] == \
        [(pto, None), (task['project'].pk, line)]
    assert all(h is None for l in following.config['lines'] for h in l['planned'])
    lines = following.config['lines']
    lines[1]['is_kept'] = True
    save_record(Actor(user=steve), {'model_name': 'time_sheet', 'id': following.pk, 'config': {'lines': lines}})
    third = _sheet(steve, [], _ms(dt.date(2026, 12, 28), 12))
    assert [l['key'] for l in third.config['lines']] == [lines[1]['key']]           # the kept line, same key


def test_a_line_changed_carries_its_unbilled_hours_with_it(steve, task):
    sheet = _sheet(steve, [{'project_id': task['project'].pk, 'order_line': task['line'].pk}])
    line = sheet.config['lines'][0]
    monday, tuesday = _entry(steve, sheet, line, 0, 2), _entry(steve, sheet, line, 1, 3)
    TimeEntry.objects.filter(pk=monday.pk).update(dt_approved=5)
    customer = task['order'].customer_id
    moved = {**line, 'order_line': None, 'customer_id': customer, 'is_billable': False}
    save_record(Actor(user=steve), {'model_name': 'time_sheet', 'id': sheet.pk, 'config': {'lines': [moved]}})
    for entry in (monday, tuesday):
        entry.refresh_from_db()
        assert (entry.order_line_id, entry.customer_id, entry.is_billable, entry.dt_approved) == (None, customer, False, 0)


# ── the week read ─────────────────────────────────────────────────────────────

def test_the_week_shows_lines_entries_by_day_and_clock_rows_beside_them(steve, task):
    from apps.core.models import Action
    action = Action.objects.create(action={'en': 'Fix the pump'}, project_id=task['project'].pk)
    sheet = _sheet(steve, [{'action_id': action.pk, 'project_id': task['project'].pk}])
    line = sheet.config['lines'][0]
    typed = _entry(steve, sheet, line, 2, 3)
    stray = _entry(steve, sheet, {**line, 'key': 'gone'}, 3, 1)                        # its line was removed
    clocked = _clock(steve, action, _ms(MONDAY + dt.timedelta(days=2), 9), _ms(MONDAY + dt.timedelta(days=2), 11))
    running = _clock(steve, action, _ms(MONDAY + dt.timedelta(days=4), 9))
    _clock(_person('Travis'), action, _ms(MONDAY, 9), _ms(MONDAY, 10))                 # someone else's
    week = _week(steve, sheet)
    assert week['days'][0] == _ms(MONDAY) and len(week['days']) == 7
    rows = {e['id']: e for e in week['entries']}
    assert set(rows) == {typed.pk, stray.pk, clocked.pk, running.pk}
    assert (rows[typed.pk]['day'], rows[typed.pk]['on_line'], rows[stray.pk]['on_line']) == (2, True, False)
    assert (rows[clocked.pk]['source'], rows[running.pk]['is_running'], rows[clocked.pk]['action']) == \
        ('clock', True, 'Fix the pump')
    assert week['clock'] == [{'action_id': action.pk, 'action': 'Fix the pump',
                              'hours': [0, 0, 2.0, 0, 0, 0, 0], 'entries': [clocked.pk, running.pk]}]
    assert [(b['day'], b['typed'], b['clock']) for b in week['both']] == [('2026-12-16', 3.0, 2.0)]


def test_the_week_shows_what_each_invoice_line_billed_against_its_quantity(steve, task):
    from apps.transactions.models import Invoice, InvoiceLine
    order = task['order']
    invoice = Invoice.objects.create(customer=order.customer, company=order.company, attention='Pat Buyer', ida='77-inv')
    billed = InvoiceLine.objects.create(invoice=invoice, line_number=1, quantity={'active': 6}, price={'unit': 100.0})
    sheet = _sheet(steve, [{'order_line': task['line'].pk}])
    line = sheet.config['lines'][0]
    made = [_entry(steve, sheet, line, day, hours) for day, hours in ((0, 2), (1, 3))]    # before the line locks
    TimeEntry.objects.filter(pk__in=[e.pk for e in made]).update(invoice_line=billed, status='billed')
    assert _week(steve, sheet)['invoices'] == [{
        'invoice_line': billed.pk, 'invoice_id': invoice.pk, 'invoice': '77-inv', 'quantity': 6.0, 'hours': 5.0,
        'difference': 1.0, 'line_key': line['key'], 'action_id': None, 'day': 1}]


# ── approval, per entry ───────────────────────────────────────────────────────

def test_approval_stamps_the_weeks_entries_and_leaves_running_clocks_out(steve, task):
    from apps.core.models import Action
    action = Action.objects.create(action={'en': 'Fix the pump'}, project_id=task['project'].pk)
    sheet = _sheet(steve, [{'action_id': action.pk}])
    line = sheet.config['lines'][0]
    typed = _entry(steve, sheet, line, 0, 3)
    flagged = _entry(steve, sheet, {**line, 'key': 'other'}, 1, 1)
    save_record(Actor(user=steve), {'model_name': 'time_entry', 'id': flagged.pk, 'status': 'delete'})
    clocked = _clock(steve, action, _ms(MONDAY, 9), _ms(MONDAY, 11))
    running = _clock(steve, action, _ms(MONDAY + dt.timedelta(days=2), 9))
    done = _approve(steve, sheet)
    assert (done['approved'], done['running']) == (2, [running.pk])
    assert [(b['typed'], b['clock']) for b in done['both']] == [(3.0, 2.0)]
    stamped = dict(TimeEntry.objects.values_list('pk', 'dt_approved'))
    assert stamped[typed.pk] and stamped[clocked.pk] and not stamped[flagged.pk] and not stamped[running.pk]
    assert TimeEntry.objects.get(pk=flagged.pk).status == 'delete'
    # a late entry waits alone; approving again takes only it
    late = _entry(steve, sheet, line, 4, 1)
    save_record(Actor(user=steve), {'model_name': 'time_entry', 'id': typed.pk, 'hours': 4})
    assert TimeEntry.objects.get(pk=typed.pk).dt_approved == 0
    assert _approve(steve, sheet, entries=[late.pk])['entries'] == [late.pk]
    assert TimeEntry.objects.get(pk=typed.pk).dt_approved == 0


def _time_roles():
    """What transactions 0073 does to a stored definition (the test database's are written after it ran)."""
    import importlib
    from apps.core.models import Setting
    from apps.core.services import access, definition
    rule = importlib.import_module('apps.transactions.migrations.0073_time_roles_and_statuses')
    for setting in Setting.objects.filter(purpose='wc:model', parent_model__in=rule.MODELS):
        Setting.objects.filter(pk=setting.pk).update(config=rule.ruled(setting.parent_model, setting.config))
    access.clear_cache()
    definition.clear()


def test_every_employee_keeps_anyones_time_and_an_admin_approves_it(steve, task):
    """The lead, 2026-12-22, from Bill's 11-28 rule: open by default; approve is an admin's, delete admin+."""
    from apps.core.services.delete import delete_record
    _time_roles()
    sam, travis = _person('Sam', role='sales'), _person('Travis', role='warehouse')
    sheet = _sheet(sam, [{'project_id': task['pto'].pk}], contact=travis.pk)
    entry = _entry(sam, sheet, sheet.config['lines'][0], 0, 2)
    assert (sheet.contact_id, entry.contact_id) == (travis.pk, travis.pk)
    assert _week(travis, sheet)['entries'][0]['id'] == entry.pk
    flagged = save_record(Actor(user=travis), {'model_name': 'time_entry', 'id': entry.pk, 'status': 'delete'}).obj
    assert TimeEntry.objects.get(pk=flagged.pk).status == 'delete'
    _refused('approve_needs_admin', _approve, sam, sheet)
    with pytest.raises(Refused):
        delete_record(Actor(user=sam), 'time_entry', entry.pk)
    delete_record(Actor(user=steve), 'time_entry', entry.pk)


def test_the_week_sheet_screen_makes_reads_and_approves_over_http(steve, task):
    from rest_framework.test import APIClient
    travis = _person('Travis')
    client = APIClient(); client.force_authenticate(user=steve)
    made = client.post('/wcapi/time_sheet/', {'dt_begin': _ms(MONDAY, 12), 'contact': travis.pk}, format='json')
    assert made.status_code in (200, 201), made.content
    sheet = TimeSheet.objects.get()
    assert sheet.contact_id == travis.pk                             # the person named, not the one typing
    saved = client.put(f'/wcapi/time_sheet/{sheet.pk}/', {'config': {'lines': [
        {'order_line': task['line'].pk, 'planned': [None, 4]}]}}, format='json')
    assert saved.status_code == 200, saved.content
    key = TimeSheet.objects.get().config['lines'][0]['key']
    typed = client.post('/wcapi/time_entry/', {'contact': travis.pk, 'time_sheet': sheet.pk, 'line_key': key,
                                               'order_line': task['line'].pk, 'dt_begin': _ms(MONDAY, 12),
                                               'hours': 1.5}, format='json')
    assert typed.status_code in (200, 201), typed.content
    week = client.post(f'/wcapi/time_sheet/{sheet.pk}/week/', {}, format='json')
    assert week.status_code == 200, week.content
    body = week.json()['data']['result']
    assert [(e['line_key'], e['hours'], e['is_approved']) for e in body['entries']] == [(key, 1.5, False)]
    done = client.post(f'/wcapi/time_sheet/{sheet.pk}/approve/', {}, format='json')
    assert done.status_code == 200, done.content
    entry = TimeEntry.objects.get()
    assert (entry.contact_id, entry.hours, entry.amount, bool(entry.dt_approved)) == \
        (travis.pk, Decimal('1.50'), Decimal('150.00'), True)


def test_the_model_definitions_list_their_purposes_and_statuses():
    from apps.core.services.field_behaviors import SEED_PURPOSES, SEED_STATUSES
    from apps.transactions.models.time_entry import PURPOSES
    assert {p['value'] for p in SEED_PURPOSES['time_entry']} == set(PURPOSES)
    assert {s['value'] for s in SEED_STATUSES['time_sheet']} == {'open', 'delete'}
    assert {s['value'] for s in SEED_STATUSES['time_entry']} == {'open', 'billed', 'delete'}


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
    pto, senior = _unbilled_item('PTO'), _item('Senior', 'time-tracking', 175)
    sheet = _sheet(steve, [{'item_id': pto.pk}, {'item_id': senior.pk, 'project_id': task['project'].pk}])
    assert [l['is_billable'] for l in sheet.config['lines']] == [False, True]
    off, billed = (_entry(steve, sheet, line, 0, 2) for line in sheet.config['lines'])
    assert (off.is_billable, off.amount) == (False, Decimal('0'))
    assert (billed.rate, billed.amount) == (Decimal('175.00'), Decimal('350.00'))
    lines = sheet.config['lines']
    lines[0]['is_billable'] = True
    save_record(Actor(user=steve), {'model_name': 'time_sheet', 'id': sheet.pk, 'config': {'lines': lines}})
    following = _sheet(steve, [], _ms(dt.date(2026, 12, 21), 12))
    assert [l['is_billable'] for l in following.config['lines']] == [True, True]
    _refused('sheet_item_not_found', _sheet, steve, [{'item_id': 987654321}], _ms(dt.date(2026, 12, 28), 12))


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


def test_time_history_is_dropped_only_when_told_and_never_on_live_data_by_accident(steve, task, monkeypatch):
    """Q480: no time history is kept; Q497: live data only at deploy, with Bill's yes."""
    from io import StringIO
    from django.core.management import CommandError, call_command
    from apps.core.models import Action
    from apps.core.services import data_set
    sheet = _sheet(steve, [{'project_id': task['pto'].pk}])
    _entry(steve, sheet, sheet.config['lines'][0], 0, 2)
    old = Action.objects.create(action={'en': 'Old'}, config={'times': {'entries': []}, 'billable': {'rate': 5}})
    out = StringIO()
    call_command('drop_time_history', stdout=out)
    assert 'Nothing deleted' in out.getvalue() and TimeEntry.objects.exists()
    monkeypatch.setattr(data_set, 'is_disposable', lambda: False)
    with pytest.raises(CommandError):
        call_command('drop_time_history', '--yes-drop-time-data', stdout=out)
    assert TimeEntry.objects.exists()
    monkeypatch.setattr(data_set, 'is_disposable', lambda: True)
    call_command('drop_time_history', '--yes-drop-time-data', stdout=out)
    old.refresh_from_db()
    assert (TimeEntry.objects.count(), TimeSheet.objects.count(), old.config) == (0, 0, {'billable': {'rate': 5}})


def test_every_status_the_door_writes_is_on_the_bundled_list():
    """A status code writes that is not listed is refused in a company (value_not_listed); the test
    database holds no list, so the bundle is read (applied was missed this way, 2026-12-23)."""
    import json
    from pathlib import Path
    from apps.transactions.models.time_entry import APPLIED, BILLED, OPEN
    root = Path(__file__).resolve().parents[1]
    for name in ('init-bundle.json', 'settings-bundle.json', 'demo-bundle.json'):
        found = []

        def walk(o):
            if isinstance(o, dict):
                if o.get('purpose') == 'wc:model' and o.get('parent_model') == 'time_entry':
                    found.append({x['value'] for x in o['config']['selectlists']['status']})
                for v in o.values():
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)
        walk(json.loads((root / name).read_text()))
        assert found, name
        for listed in found:
            assert {OPEN, APPLIED, BILLED, 'delete'} <= listed, name


@pytest.mark.django_db
def test_a_delete_refusal_spells_the_model_as_it_is_named():
    """Watched pass fix 5: "time_entry", never "timeentry"."""
    from apps.core.services.delete import delete_record
    from apps.core.services.door import Actor, Refused
    person = _person('nobody', role='production')
    with pytest.raises(Refused) as refused:
        delete_record(Actor(user=person), 'time_entry', 1)
    assert 'time_entry' in refused.value.message and 'timeentry' not in refused.value.message


@pytest.mark.django_db
def test_my_week_refuses_an_item_that_is_not_a_time_item(steve):
    """Q526: only items with purpose time-tracking go on a week, with a coaching note."""
    from apps.core.services.door import Refused
    widget = _item('Widget', 'product', 10)
    with pytest.raises(Refused) as refused:
        _sheet(steve, [{'item_id': widget.pk}])
    assert refused.value.code == 'time_item_purpose' and 'time-tracking' in refused.value.message
    hourly = _item('Hourly', 'time-tracking', 100)
    assert _sheet(steve, [{'item_id': hourly.pk}]).config['lines'][0]['item_id'] == hourly.pk


@pytest.mark.django_db
def test_a_new_star_joins_the_current_and_later_weeks_never_past_ones(steve):
    """Q527: starring a line adds it to the person's weeks already made from the current week on."""
    from apps.transactions.services.time_sheet import week_begin
    from django.utils import timezone
    now = week_begin(int(timezone.now().timestamp() * 1000))
    week = 7 * 24 * 3600 * 1000
    hourly = _item('Starred', 'time-tracking', 100)
    past = _sheet(steve, [{'item_id': hourly.pk}], moment=now - week + 43_200_000)
    current = _sheet(steve, [{'item_id': hourly.pk}], moment=now + 43_200_000)
    nxt = _sheet(steve, [{'item_id': hourly.pk}], moment=now + week + 43_200_000)
    other = _item('Other', 'time-tracking', 90)
    lines = [*past.config['lines'], {'item_id': other.pk, 'is_kept': True}]
    save_record(Actor(user=steve), {'model_name': 'time_sheet', 'id': past.pk, 'config': {'lines': lines}})
    for sheet, has in ((current, True), (nxt, True)):
        sheet.refresh_from_db()
        assert any(l['item_id'] == other.pk for l in sheet.config['lines']) is has
    lines = [*current.config['lines'], {'item_id': _item('Third', 'time-tracking', 80).pk, 'is_kept': True}]
    save_record(Actor(user=steve), {'model_name': 'time_sheet', 'id': current.pk, 'config': {'lines': lines}})
    past.refresh_from_db(); nxt.refresh_from_db()
    third = current.config['lines'][-1]
    assert not any(l['item_id'] == lines[-1]['item_id'] for l in past.config['lines'])          # never a past week
    assert any(l['item_id'] == lines[-1]['item_id'] for l in nxt.config['lines'])
    assert len([l for l in nxt.config['lines'] if l['item_id'] == other.pk]) == 1               # not twice
