"""The clock on an action: one writer, the server (Bill, 2026-12-19, Q396, Q398)."""
import uuid

import pytest

from apps.core.models import Action, Contact
from apps.core.services import action_clock
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.core.services.verbs import run_command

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


def test_a_clock_is_started_and_stopped_by_the_server(steve, at):
    action = _action(steve)
    began = at(1)
    made = _do(steve, 'clock_in', action, reason='Walk the bank')
    assert [(r['action_id'], r['action'], r['dt_in'], r['reason']) for r in _clocks(steve)] == [
        (action.pk, 'Survey', began, 'Walk the bank')]
    assert [r['id'] for r in made['running']] == [made['span_id']]
    at(3)
    done = _do(steve, 'clock_out', action)
    span = done['times']['entries'][0]
    assert (span['who'], span['elapsed_ms'], done['times']['total_elapsed_ms'], done['running']) == (steve.pk, 2 * HOUR, 2 * HOUR, [])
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
    first.refresh_from_db()
    assert first.config['times']['total_elapsed_ms'] == 2 * HOUR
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


def test_a_form_saved_late_does_not_restart_or_rewrite_a_clock(steve, at):
    action = _action(steve)
    _do(steve, 'clock_in', action)
    action.refresh_from_db()
    stale = action.config
    at(1)
    _do(steve, 'clock_out', action)
    for config in (stale, {'mode': 'update', 'value': stale}):
        save_record(Actor(user=steve), {'model_name': 'action', 'id': action.pk, 'config': config})
        action.refresh_from_db()
        assert action.config['times']['entries'][0]['elapsed_ms'] == HOUR
    made = save_record(Actor(user=steve), {'model_name': 'action', 'action': 'Copied', 'config': {
        'times': {'entries': [{'id': 'x', 'who': steve.pk, 'dt_in': 1, 'linked': {'time_sheet': 1}}]}}})
    assert action_clock.entries_of(Action.objects.get(pk=made.obj_id)) == []


def test_a_past_piece_of_time_is_added_corrected_and_removed(steve, at):
    action, now = _action(steve), at(10)
    added = _do(steve, 'clock_change', action, dt_in=now - 4 * HOUR, dt_out=now - 2 * HOUR, reason='Forgot the clock')
    span_id = added['span_id']
    assert added['times']['total_elapsed_ms'] == 2 * HOUR
    changed = _do(steve, 'clock_change', action, span=span_id, dt_in=now - 5 * HOUR, percent_active=50, notes='Rain', tags=['site'])
    span = changed['times']['entries'][0]
    assert (span['elapsed_ms'], changed['times']['total_active_ms'], span['notes'], span['tags'], span['reason']) == (
        3 * HOUR, 1.5 * HOUR, 'Rain', ['site'], 'Forgot the clock')
    for code, body in (('clock_needs_times', {'dt_in': now - HOUR}),
                       ('clock_order', {'dt_in': now - HOUR, 'dt_out': now - 2 * HOUR}),
                       ('clock_future', {'dt_in': now - HOUR, 'dt_out': now + HOUR}),
                       ('clock_time', {'dt_in': 'Monday', 'dt_out': now}),
                       ('clock_too_long', {'dt_in': now - 30 * HOUR, 'dt_out': now}),
                       ('clock_share', {'span': span_id, 'percent_active': 140}),
                       ('clock_not_found', {'span': 'nothing', 'reason': 'x'})):
        _refused(code, steve, 'clock_change', action, **body)
    assert _do(steve, 'clock_remove', action, span=span_id)['times'] == {
        'entries': [], 'total_elapsed_ms': 0, 'total_active_ms': 0}


def test_a_forgotten_clock_asks_when_the_work_really_stopped(steve, at):
    action, began = _action(steve), at(0)
    _do(steve, 'clock_in', action)
    at(120)
    _refused('clock_too_long', steve, 'clock_out', action)
    _refused('clock_too_long', steve, 'clock_in', _action(steve, 'Next'), running='stop')
    done = _do(steve, 'clock_out', action, dt_out=began + 3 * HOUR)
    assert (done['times']['total_elapsed_ms'], done['running']) == (3 * HOUR, [])


def test_time_on_a_week_sheet_is_taken_back_before_it_is_changed(steve, at):
    action, now = _action(steve), at(10)
    span_id = _do(steve, 'clock_change', action, dt_in=now - 2 * HOUR, dt_out=now)['span_id']
    action.refresh_from_db()
    action.config['times']['entries'][0]['linked'] = {'time_sheet': 7, 'day': 0, 'hours': 2}
    action.save(update_fields=['config'])
    _refused('clock_on_sheet', steve, 'clock_change', action, span=span_id, dt_in=now - HOUR)
    _refused('clock_on_sheet', steve, 'clock_remove', action, span=span_id)
    said = _do(steve, 'clock_change', action, span=span_id, reason='Bank survey')['times']['entries'][0]
    assert (said['reason'], said['linked']['time_sheet']) == ('Bank survey', 7)


def test_a_clock_needs_a_person(at, steve):
    with pytest.raises(Refused) as refusal:
        run_command(Actor.system(source='command'), 'clock_in', 'action', _action(steve).pk, {})
    assert refusal.value.code == 'clock_needs_person'


def test_a_browser_names_the_span_it_changes_and_removes():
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
        return [(s['id'], s['reason']) for s in Action.objects.get(pk=action.pk).config['times']['entries']]

    [(first, _)] = send('clock_change', dt_in=now - 3 * HOUR, dt_out=now - 2 * HOUR)
    (_, (second, _)) = send('clock_change', dt_in=now - 2 * HOUR, dt_out=now - HOUR)
    assert send('clock_change', span=first, reason='Survey') == [(first, 'Survey'), (second, '')]
    assert send('clock_change', span=second, dt_out=now) == [(first, 'Survey'), (second, '')]
    assert send('clock_remove', span=first) == [(second, '')]
