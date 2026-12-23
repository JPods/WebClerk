"""The clock on an action writes time entries (Bill, 2026-12-21, revision 6; Q396, Q398, Q478)."""
import uuid

import pytest

from apps.core.models import Action, Contact
from apps.core.services import action_clock
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.core.services.verbs import run_command
from apps.transactions.models import TimeEntry

pytestmark = pytest.mark.django_db
HOUR = 3600000


def _person(name, role='admin'):
    return Contact.objects.create(email=f'{name}-{uuid.uuid4().hex[:8]}@example.com', role=role, attention=name)


@pytest.fixture
def steve():
    return _person('Steve')


@pytest.fixture
def at(monkeypatch):
    """Set the server's clock: at(hours) is that many hours after a fixed moment."""
    start = 1797300000000
    def set_to(hours):
        monkeypatch.setattr(action_clock, 'now_ms', lambda: start + int(hours * HOUR))
        return start + int(hours * HOUR)
    set_to(0)
    return set_to


def _action(person, text='Survey'):
    return Action.objects.get(pk=save_record(Actor(user=person), {'model_name': 'action', 'action': text}).obj_id)


def _do(person, verb, action, **body):
    return run_command(Actor(user=person), verb, 'action', action.pk, body)


def _clocks(person, whose=None):
    return run_command(Actor(user=person), 'clocks', 'contact', (whose or person).pk, {})['running']


def _refused(code, *args, **body):
    with pytest.raises(Refused) as refusal:
        _do(*args, **body)
    assert refusal.value.code == code
    return refusal.value


def _pieces(action):
    return list(TimeEntry.objects.filter(action_id=action.pk, source='clock').order_by('dt_begin', 'id'))


def test_a_clock_is_started_and_stopped_by_the_server(steve, at):
    action = _action(steve)
    began = at(1)
    made = _do(steve, 'clock_in', action, reason='Walk the bank')
    assert [(r['action_id'], r['action'], r['dt_begin'], r['notes']) for r in _clocks(steve)] == [
        (action.pk, 'Survey', began, 'Walk the bank')]
    assert [r['id'] for r in made['running']] == [made['span_id']]
    assert [(e['dt_end'], e['hours']) for e in made['entries']] == [(None, 0.0)]
    at(3)
    done = _do(steve, 'clock_out', action)
    [piece] = done['entries']
    assert (piece['contact_id'], piece['dt_end'] - piece['dt_begin'], piece['hours'], done['running']) == \
        (steve.pk, 2 * HOUR, 2.0, [])
    entry = TimeEntry.objects.get()
    assert (entry.source, entry.contact_id, entry.action_id, entry.notes, entry.dt_approved) == \
        ('clock', steve.pk, action.pk, 'Walk the bank', 0)
    _refused('clock_not_running', steve, 'clock_out', action)


def test_a_second_clock_asks_what_to_do_with_the_first(steve, at):
    first, second, third = _action(steve, 'First'), _action(steve, 'Second'), _action(steve, 'Third')
    _do(steve, 'clock_in', first)
    at(1)
    asked = _refused('clock_running', steve, 'clock_in', second)
    assert '"First"' in str(asked) or '"First"' in asked.message
    assert [r['action'] for r in _clocks(steve)] == ['First']                   # asking changed nothing
    _do(steve, 'clock_in', second, running='keep')
    assert [r['action'] for r in _clocks(steve)] == ['First', 'Second']
    at(2)
    _do(steve, 'clock_in', third, running='stop')
    assert [r['action'] for r in _clocks(steve)] == ['Third']
    assert [p.hours for p in _pieces(first)] == [2]
    _refused('clock_already_on', steve, 'clock_in', third, running='keep')


def test_two_people_time_the_same_action_apart(steve, at):
    action, ann = _action(steve), _person('Ann')
    _do(steve, 'clock_in', action)
    _do(ann, 'clock_in', action)
    at(1)
    _do(ann, 'clock_out', action)
    assert (len(_clocks(steve)), _clocks(ann)) == (1, [])
    with pytest.raises(Refused) as refusal:
        _clocks(ann, steve)
    assert refusal.value.code == 'clock_not_yours'
    assert sorted(p.contact_id for p in _pieces(action)) == sorted([steve.pk, ann.pk])


def test_a_person_cannot_restart_or_rewrite_a_clock_by_a_save(steve, at):
    action = _action(steve)
    piece = _do(steve, 'clock_in', action)['span_id']
    at(1)
    _do(steve, 'clock_out', action)
    save_record(Actor(user=steve), {'model_name': 'time_entry', 'id': piece, 'dt_end': None, 'source': 'typed'})
    entry = TimeEntry.objects.get(pk=piece)
    assert (entry.source, entry.dt_end - entry.dt_begin, entry.hours) == ('clock', HOUR, 1)


def test_a_past_piece_of_time_is_added_corrected_and_removed(steve, at):
    action, now = _action(steve), at(10)
    added = _do(steve, 'clock_change', action, dt_in=now - 4 * HOUR, dt_out=now - 2 * HOUR, reason='Forgot the clock')
    span_id = added['span_id']
    assert [e['hours'] for e in added['entries']] == [2.0]
    changed = _do(steve, 'clock_change', action, span=span_id, dt_in=now - 5 * HOUR, percent_active=50, notes='Rain')
    [piece] = changed['entries']
    assert (piece['dt_end'] - piece['dt_begin'], piece['percent_active'], piece['hours'], piece['notes']) == (
        3 * HOUR, 50, 1.5, 'Rain')
    for code, body in (('clock_needs_times', {'dt_in': now - HOUR}),
                       ('clock_order', {'dt_in': now - HOUR, 'dt_out': now - 2 * HOUR}),
                       ('clock_future', {'dt_in': now - HOUR, 'dt_out': now + HOUR}),
                       ('clock_time', {'dt_in': 'Monday', 'dt_out': now}),
                       ('clock_too_long', {'dt_in': now - 30 * HOUR, 'dt_out': now}),
                       ('clock_share', {'span': span_id, 'percent_active': 140}),
                       ('clock_same_start', {'dt_in': now - 5 * HOUR, 'dt_out': now - 4 * HOUR}),
                       ('clock_not_found', {'span': 'nothing', 'reason': 'x'})):
        _refused(code, steve, 'clock_change', action, **body)
    assert _do(steve, 'clock_remove', action, span=span_id)['entries'] == []


def test_a_forgotten_clock_asks_when_the_work_really_stopped(steve, at):
    action, began = _action(steve), at(0)
    _do(steve, 'clock_in', action)
    at(120)
    _refused('clock_too_long', steve, 'clock_out', action)
    _refused('clock_too_long', steve, 'clock_in', _action(steve, 'Next'), running='stop')
    done = _do(steve, 'clock_out', action, dt_out=began + 3 * HOUR)
    assert ([e['hours'] for e in done['entries']], done['running']) == ([3.0], [])


def test_approved_time_waits_again_when_changed_and_billed_time_is_locked(steve, at):
    from apps.core.services.door import Actor as A
    action, now = _action(steve), at(10)
    span_id = _do(steve, 'clock_change', action, dt_in=now - 2 * HOUR, dt_out=now)['span_id']
    save_record(A.system(source='command'), {'model_name': 'time_entry', 'id': span_id}, server_set={'dt_approved': 5})
    _do(steve, 'clock_change', action, span=span_id, reason='Bank survey')
    assert TimeEntry.objects.get(pk=span_id).dt_approved == 5                      # notes leave it approved
    _do(steve, 'clock_change', action, span=span_id, dt_in=now - HOUR)
    assert TimeEntry.objects.get(pk=span_id).dt_approved == 0                      # a late change waits alone
    TimeEntry.objects.filter(pk=span_id).update(invoice_line_id=None)
    from apps.transactions.models import Invoice, InvoiceLine
    from apps.orgs.models import OrgBase
    buyer = OrgBase.objects.create(company='Clock Buyer', org_type='customer', is_active=True)
    invoice = Invoice.objects.create(customer=buyer, company={'id': buyer.pk, 'name': 'Clock Buyer'}, attention='Pat')
    line = InvoiceLine.objects.create(invoice=invoice, line_number=1, quantity={'active': 1}, price={'unit': 1.0})
    TimeEntry.objects.filter(pk=span_id).update(invoice_line=line, status='billed')
    _refused('time_billed', steve, 'clock_change', action, span=span_id, dt_in=now - 2 * HOUR)
    _refused('time_billed', steve, 'clock_remove', action, span=span_id)


def test_clock_time_goes_where_the_action_bills(steve, at):
    from apps.orgs.models import OrgBase
    from apps.transactions.models import Order, OrderLine
    buyer = OrgBase.objects.create(company='Clock Buyer', org_type='customer', is_active=True)
    order = Order.objects.create(customer=buyer, ida=f'{uuid.uuid4().hex[:6]}-so', attention='Pat',
                                 company={'id': buyer.pk, 'name': 'Clock Buyer'})
    line = OrderLine.objects.create(order=order, line_number=1, quantity={'active': 10}, price={'unit': 90.0})
    now = at(10)
    cases = (({'record_id': order.pk, 'ida': order.ida, 'customer_id': buyer.pk}, ('order_line_id', line.pk)),
             ({'customer_id': buyer.pk}, ('customer_id', buyer.pk)),
             ({'record_id': order.pk, 'customer_id': buyer.pk, 'is_billable': False}, (None, None)))
    for n, (billable, (field, value)) in enumerate(cases):
        action = Action.objects.create(action={'en': f'Pump {n}'}, config={'billable': billable})
        span = _do(steve, 'clock_change', action, dt_in=now - 2 * HOUR, dt_out=now - HOUR)['span_id']
        entry = TimeEntry.objects.get(pk=span)
        where = {f: getattr(entry, f) for f in ('order_line_id', 'customer_id', 'invoice_id') if getattr(entry, f)}
        assert where == ({field: value} if field else {}), billable
        assert entry.is_billable == (field is not None)
    assert TimeEntry.objects.filter(order_line=line).get().rate == 90


def _where(entry):
    entry.refresh_from_db()
    return {f: getattr(entry, f) for f in ('order_line_id', 'customer_id', 'invoice_id') if getattr(entry, f)}


def test_clock_time_takes_the_bill_to_on_screen_and_follows_it_until_billed(steve, at):
    """Q516: a piece made before the action is saved goes where the screen bills; a bill-to saved
    later moves the open pieces, and never the billed ones."""
    from apps.orgs.models import OrgBase
    from apps.transactions.models import Order, OrderLine
    buyer = OrgBase.objects.create(company='Shown Buyer', org_type='customer', is_active=True)
    order = Order.objects.create(customer=buyer, ida=f'{uuid.uuid4().hex[:6]}-so', attention='Pat',
                                 company={'id': buyer.pk, 'name': 'Shown Buyer'})
    line = OrderLine.objects.create(order=order, line_number=1, quantity={'active': 10}, price={'unit': 90.0})
    action = _action(steve)
    shown = {'model_name': 'order', 'ida': order.ida, 'is_billable': True}
    now = at(10)
    first = TimeEntry.objects.get(pk=_do(steve, 'clock_change', action, dt_in=now - 3 * HOUR, dt_out=now - 2 * HOUR,
                                         billable=shown)['span_id'])
    second = TimeEntry.objects.get(pk=_do(steve, 'clock_in', action, billable=shown)['span_id'])
    assert _where(first) == _where(second) == {'order_line_id': line.pk}
    TimeEntry.objects.filter(pk=first.pk).update(status='billed')          # as an invoice would leave it
    save_record(Actor(user=steve), {'model_name': 'action', 'id': action.pk,
                                    'config': {'billable': {'customer_id': buyer.pk, 'is_billable': True}}})
    assert _where(second) == {'customer_id': buyer.pk}
    assert _where(first) == {'order_line_id': line.pk}
    with pytest.raises(Refused) as refusal:
        _do(steve, 'clock_change', action, dt_in=now - 5 * HOUR, dt_out=now - 4 * HOUR, billable={'ida': 'no-such-so'})
    assert refusal.value.code == 'bill_order_not_found'


def test_a_clock_needs_a_person(at, steve):
    with pytest.raises(Refused) as refusal:
        run_command(Actor.system(source='command'), 'clock_in', 'action', _action(steve).pk, {})
    assert refusal.value.code == 'clock_needs_person'


def test_a_browser_names_the_piece_it_changes_and_removes():
    """Through the route the screen uses, which keeps ``id`` for the record (landing, 2026-12-19)."""
    from rest_framework.test import APIClient
    steve = _person('steve-http')
    action = _action(steve)
    now = action_clock.now_ms()
    client = APIClient()
    client.force_authenticate(user=steve)

    def send(verb, **body):
        answer = client.post(f'/wcapi/action/{action.pk}/{verb}/', body, format='json')
        assert answer.status_code == 200, answer.content
        return [(e['id'], e['notes']) for e in answer.json()['data']['result']['entries']]

    [(first, _)] = send('clock_change', dt_in=now - 3 * HOUR, dt_out=now - 2 * HOUR)
    (_, (second, _)) = send('clock_change', dt_in=now - 2 * HOUR, dt_out=now - HOUR)
    assert send('clock_change', span=first, reason='Survey') == [(first, 'Survey'), (second, '')]
    assert send('clock_change', span=second, dt_out=now) == [(first, 'Survey'), (second, '')]
    assert send('clock_remove', span=first) == [(second, '')]
