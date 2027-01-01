"""Demo Actions written with 1 as the lowest are turned round, by what their writer put on them and never by the number
alone (Bill, 2027-01-01, Q919)."""
import pytest
from django.core.management import CommandError, call_command

from apps.core.models import Action, Log, Setting

pytestmark = pytest.mark.django_db
OLD = 1_790_000_000_000          # September 2026, before the fix
REPORTER = {'issue_type': 'bug', 'reporter': {'contact_id': 1}, 'context': {'submitted_at': '2026-09-13T20:22:31Z'}}
#: what the writer puts on it, the number it gave, the number it gives now
WRITTEN = [
    (dict(refs={'hook_fault': {'key': 'k'}}), 4, 1),
    (dict(refs={'stuck_stock': {'key': 'stuck-stock'}}), 4, 1),
    (dict(refs={'cost_log': {'standing': True}}), 3, 2),
    (dict(action={'en': 'Negative inventory: A-1'}, description={'en': 'A-1 went negative by 2 units. Reason: sold.'}), 3, 2),
    (dict(action={'en': 'Below-margin price: A-1'}, description={'en': 'A-1 priced at $1 is 0% margin, below the 10% floor.'}), 1, 5),
    (dict(refs={'alice': {'audit_type': 'report_quality'}}), 2, 3),
    (dict(metadata={'type': 'small-sting', 'severity': 5}), 5, 1),
    (dict(metadata={'type': 'small-sting', 'severity': 2}), 2, 4),
    (dict(metadata=REPORTER), 4, 1), (dict(metadata=REPORTER), 3, 2), (dict(metadata=REPORTER), 2, 3), (dict(metadata=REPORTER), 1, 5),
]


@pytest.fixture(autouse=True)
def demo(settings):
    settings.DATA_SET_KIND = 'demo'
    company = Setting.objects.get(purpose='wc:company_profile')
    company.config = {**(company.config or {}), 'data_set': {'kind': 'demo'}}
    company.save()


def _action(priority, created=OLD, **fields):
    made = Action.objects.create(**{'action': {'en': 'Call the buyer'}, 'priority': priority, **fields})
    Action.objects.filter(pk=made.pk).update(dt_created=created, priority=priority)
    return made


def _now(action):
    return Action.objects.get(pk=action.pk).priority


def _apply(backup_file, *more):
    call_command('conform_action_priority', '--apply', '--backup', backup_file, *more)


def test_each_writers_actions_get_the_number_it_gives_now_once_and_logged(backup_file, capsys):
    made = [(_action(old, **fields), old, new) for fields, old, new in WRITTEN]
    call_command('conform_action_priority')
    assert f'{len(made)} Action(s) would change' in capsys.readouterr().out
    assert [_now(a) for a, _old, _new in made] == [old for _a, old, _new in made]            # a bare run writes nothing
    _apply(backup_file)
    assert [_now(a) for a, _old, _new in made] == [new for _a, _old, new in made]
    for action, old, new in made:
        entry = Log.objects.get(model_name='action', record_id=action.pk, config__changes__has_key='priority')
        assert entry.config['changes']['priority'] == {'old': old, 'new': new}
    capsys.readouterr()
    _apply(backup_file)                                                                       # a second run
    assert '0 Action(s) changed' in capsys.readouterr().out
    assert [_now(a) for a, _old, _new in made] == [new for _a, _old, new in made]


def test_a_number_alone_is_no_evidence(backup_file):
    plain = [_action(n) for n in (1, 3, 4, 5, 6)]
    title_only = _action(3, action={'en': 'Negative inventory: what to do about it'})
    after_the_fix = _action(4, created=1_900_000_000_000, refs={'hook_fault': {'key': 'k'}})
    _apply(backup_file)
    assert [_now(a) for a in plain] == [1, 3, 4, 5, 6] and _now(title_only) == 3 and _now(after_the_fix) == 4


def test_a_priority_a_person_set_stands_and_is_told(backup_file, capsys):
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    chosen = _action(1, refs={'hook_fault': {'key': 'k'}})
    save_record(Actor.system(), {'id': chosen.pk, 'priority': 4}, model_key='action')
    unsure = _action(3, project_name='Issues')
    _apply(backup_file)
    said = capsys.readouterr().out
    assert _now(chosen) == 4 and _now(unsure) == 3
    assert f'Left alone: Action {chosen.pk}' in said and f'Left alone: Action {unsure.pk}' in said


def test_before_says_when_the_fix_was_installed_here(backup_file):
    late = _action(4, created=1_800_000_000_000, refs={'hook_fault': {'key': 'k'}})           # 2027-01-15
    _apply(backup_file)
    assert _now(late) == 4
    _apply(backup_file, '--before', '2027-02-01T00:00:00Z')
    assert _now(late) == 1


@pytest.mark.parametrize('server', ['live', 'training'])
def test_data_that_is_not_demo_is_refused(settings, server, backup_file):
    settings.DATA_SET_KIND = server
    hook = _action(4, refs={'hook_fault': {'key': 'k'}})
    for args in ((), ('--apply', '--backup', backup_file)):
        with pytest.raises(CommandError, match='demo data only'):
            call_command('conform_action_priority', *args)
    assert _now(hook) == 4
