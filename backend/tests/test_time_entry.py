"""A time entry: hours for one person, one day, one piece of work (Bill, 2026-12-14)."""
import datetime as dt
import uuid
from decimal import Decimal

import pytest

from apps.core.models import Contact
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.transactions.models import Order, OrderLine, TimeEntry
from apps.transactions.models.project import Project

pytestmark = pytest.mark.django_db
DAY = dt.date(2026, 12, 14)


def _person(name):
    return Contact.objects.create(email=f'{name}-{uuid.uuid4().hex[:8]}@example.com', role='admin', attention=name)


@pytest.fixture
def steve():
    return _person('Steve')


@pytest.fixture
def task():
    """A contract task line sold as hours at 100, on an order its project lists."""
    from apps.orgs.models import OrgBase
    buyer = OrgBase.objects.create(company='Time Buyer', org_type='customer', is_active=True)
    project = Project.objects.create(name='Creek work')
    order = Order.objects.create(customer=buyer, refs={'links': {'project': [{'id': project.pk}]}})
    line = OrderLine.objects.create(order=order, line_number=1, quantity={'active': 40},
                                    price={'unit': 100.0, 'is_fixed': True})
    return {'line': line, 'project': project}


def _save(person, **fields):
    row = {'model_name': 'time_entry', 'work_date': DAY.isoformat(), **fields}
    return TimeEntry.objects.get(pk=save_record(Actor(user=person), row).obj_id)


def test_hours_on_a_task_line_take_its_project_and_rate_and_are_priced_by_the_server(steve, task):
    entry = _save(steve, order_line=task['line'].pk, hours=2.5, amount=9999)
    assert entry.contact_id == steve.pk                      # the person saving it
    assert entry.project_id == task['project'].pk
    assert (entry.rate, entry.amount) == (Decimal('100.00'), Decimal('250.00'))
    assert (entry.purpose, entry.status) == ('actual', 'open')


def test_a_rate_typed_on_the_entry_is_kept_and_unbillable_hours_have_no_amount(steve, task):
    assert _save(steve, order_line=task['line'].pk, hours=2, rate=185).amount == Decimal('370.00')
    off = _save(steve, project_id=task['project'].pk, hours=8, rate=185, is_billable=False)
    assert off.amount == Decimal('0')


def test_one_entry_per_person_day_work_and_purpose(steve, task):
    first = _save(steve, order_line=task['line'].pk, hours=2)
    with pytest.raises(Refused) as refused:
        _save(steve, order_line=task['line'].pk, hours=1)
    assert refused.value.code == 'time_entry_exists' and refused.value.details['id'] == first.pk
    _save(steve, order_line=task['line'].pk, hours=1, purpose='planned')     # a forecast beside it
    _save(_person('Travis'), order_line=task['line'].pk, hours=1)            # another person
    changed = save_record(Actor(user=steve), {'model_name': 'time_entry', 'id': first.pk, 'hours': 3})
    assert TimeEntry.objects.get(pk=changed.obj_id).amount == Decimal('300.00')


def test_what_is_not_a_time_entry_is_refused_with_its_reason(steve, task):
    for fields, code in (({'hours': 2}, 'time_needs_work'),
                         ({'project_id': task['project'].pk, 'hours': 25}, 'time_hours'),
                         ({'project_id': task['project'].pk, 'hours': -1}, 'time_hours'),
                         ({'project_id': task['project'].pk, 'hours': 1, 'purpose': 'wished'}, 'time_purpose')):
        with pytest.raises(Refused) as refused:
            _save(steve, **fields)
        assert refused.value.code == code


def test_billed_hours_are_locked_but_their_notes_are_not(steve, task):
    from apps.transactions.models import Invoice, InvoiceLine
    entry = _save(steve, order_line=task['line'].pk, hours=2)
    invoice = Invoice.objects.create(customer=task['line'].order.customer)
    billed_on = InvoiceLine.objects.create(invoice=invoice, line_number=1, quantity={'active': 2},
                                           price={'unit': 100.0})
    TimeEntry.objects.filter(pk=entry.pk).update(invoice_line=billed_on, status='billed')
    with pytest.raises(Refused) as refused:
        save_record(Actor(user=steve), {'model_name': 'time_entry', 'id': entry.pk, 'hours': 5})
    assert refused.value.code == 'time_billed'
    save_record(Actor(user=steve), {'model_name': 'time_entry', 'id': entry.pk, 'notes': 'Site visit'})
    entry.refresh_from_db()
    assert (entry.hours, entry.notes, entry.status) == (Decimal('2.00'), 'Site visit', 'billed')


def test_a_cell_of_the_week_sheet_is_made_in_one_call(steve, task):
    from rest_framework.test import APIClient
    client = APIClient(); client.force_authenticate(user=steve)
    made = client.post('/wcapi/time_entry/', {'work_date': DAY.isoformat(), 'order_line': task['line'].pk,
                                              'hours': 1.5, 'notes': 'Design review'}, format='json')
    assert made.status_code in (200, 201), made.content
    entry = TimeEntry.objects.get(contact=steve)
    assert (entry.hours, entry.amount, entry.notes) == (Decimal('1.50'), Decimal('150.00'), 'Design review')
    listed = client.get('/wcapi/time_entry/', {'contact_id': steve.pk, 'work_date__gte': '2026-12-14',
                                               'work_date__lte': '2026-12-20'})
    assert listed.status_code == 200 and len(listed.json()['data']['results']) == 1


def test_hours_entered_for_another_person_are_theirs(steve, task):
    """The sheet names whose week it is: the new entry carries that person, not the one typing."""
    from rest_framework.test import APIClient
    travis = _person('Travis')
    client = APIClient(); client.force_authenticate(user=steve)
    made = client.post('/wcapi/time_entry/', {'work_date': DAY.isoformat(), 'order_line': task['line'].pk,
                                              'hours': 4, 'purpose': 'planned', 'contact': travis.pk}, format='json')
    assert made.status_code in (200, 201), made.content
    entry = TimeEntry.objects.get()
    assert (entry.contact_id, entry.purpose, entry.hours) == (travis.pk, 'planned', Decimal('4.00'))


def test_the_model_definition_lists_the_two_purposes():
    from apps.core.services.field_behaviors import SEED_PURPOSES
    from apps.transactions.models.time_entry import PURPOSES
    assert {p['value'] for p in SEED_PURPOSES['time_entry']} == set(PURPOSES)
