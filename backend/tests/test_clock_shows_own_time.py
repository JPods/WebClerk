"""The clock on an action shows a person their own time, and other people's only as their role reads it (review change 7).

Each clock command answered with every person's name, hours and notes on the action. A rep, who
reads no time entry, clocked in and got them all.
"""
import pytest

from apps.core.models import Action, Contact, Setting
from apps.core.services import access
from apps.core.services.door import Actor
from apps.core.services.save import save_record
from apps.core.services.verbs import run_command
from tests.command_roles import login, result, run, shipped_access  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def timed(shipped_access):
    """An action Steve has clocked an hour on, with a note of his own."""
    steve = Contact.objects.create(email='steve-clock@example.com', role='admin', attention='Steve')
    action = Action.objects.get(pk=save_record(Actor(user=steve), {
        'model_name': 'action', 'action': {'en': 'Survey the creek'}}).obj_id)
    Action.objects.filter(pk=action.pk).update(security_level=1)
    run_command(Actor(user=steve), 'clock_in', 'action', action.pk, {'reason': 'slow going at the creek'})
    run_command(Actor(user=steve), 'clock_out', 'action', action.pk, {})
    return steve, action


def _a_reps_action(action):
    person, client = login('rep')
    Action.objects.filter(pk=action.pk).update(refs={'links': {'contact': [{'id': person.pk}]}})
    return person, client


def test_a_rep_who_clocks_in_sees_their_own_time_and_nobody_elses(timed):
    steve, action = timed
    person, client = _a_reps_action(action)

    response = run(client, 'action', action.pk, 'clock_in', {'reason': 'a call with the buyer'})

    answer = result(response)
    assert [(e['contact_id'], e['notes']) for e in answer['entries']] == [(person.pk, 'a call with the buyer')]
    assert [r['action_id'] for r in answer['running']] == [action.pk]
    said = response.content.decode()
    assert 'Steve' not in said and 'slow going' not in said

    for verb, body in (('clock_out', {}), ('clock_change', {'span': answer['span_id'], 'reason': 'two calls'}),
                       ('clock_remove', {'span': answer['span_id']})):
        again = run(client, 'action', action.pk, verb, body)
        assert again.status_code == 200, (verb, again.content)
        assert 'Steve' not in again.content.decode() and 'slow going' not in again.content.decode(), verb
        assert all(e['contact_id'] == person.pk for e in again.json()['data']['result']['entries'])


def test_a_role_that_reads_only_its_own_time_sees_only_its_own(timed):
    steve, action = timed
    person, client = login('sales')
    setting = Setting.objects.get(purpose='wc:model', parent_model='time_entry')
    roles = setting.config['access']['roles']
    roles['sales'] = {**roles['sales'], 'scope': {'contact_id': '$user.contact_id'}}
    setting.save()
    access.clear_cache()

    answer = result(run(client, 'action', action.pk, 'clock_in'))

    assert [e['contact_id'] for e in answer['entries']] == [person.pk]


def test_an_employee_who_reads_time_still_sees_everyones(timed):
    steve, action = timed
    person, client = login('support')

    answer = result(run(client, 'action', action.pk, 'clock_in'))

    assert [(e['contact_id'], e['person']) for e in answer['entries']] == [
        (steve.pk, 'Steve'), (person.pk, 'Support Tester')]
    assert answer['entries'][0]['notes'] == 'slow going at the creek' and answer['entries'][0]['hours'] is not None


def test_a_persons_running_clocks_are_still_theirs_to_read(timed):
    _steve, action = timed
    person, client = _a_reps_action(action)
    result(run(client, 'action', action.pk, 'clock_in'))

    answer = result(run(client, 'contact', person.pk, 'clocks'))

    assert [(r['action_id'], r['action']) for r in answer['running']] == [(action.pk, 'Survey the creek')]
