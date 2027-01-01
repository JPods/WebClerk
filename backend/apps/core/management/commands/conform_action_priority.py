"""Turn round the priority of demo Actions that were written with the numbers reversed (Bill, 2027-01-01, Q919: "they
do not really matter except to train users, so we should make them consistent").

1 is the highest. Until 7d27c068 the writers below numbered 1 low to 4 critical (a Small-Sting: its severity, 5 the
worst), so a failing hook stood at "4 - Normal". This gives each Action they made the number its writer gives now.

An Action is changed only when all of this holds, never by its number alone:
- what its writer puts on it is there (a mark in refs or metadata, or the writer's own title and description);
- it was made before the fix (--before, when the fix reached this installation later than it was written);
- it still holds the number the writer gave it, and no change of its priority is in the log: a person's choice, or
  this command's own, stands. So a second run changes nothing.
What looks like a writer's and cannot be told is listed and left alone. Each change is an ordinary save, logged.

DEMO DATA ONLY: refuses any other (core/services/data_set.py).

    manage.py conform_action_priority                            # dry run: every Action, old to new, and why
    manage.py conform_action_priority --apply --backup FILE
"""
from datetime import datetime, timezone

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.core.services import named_backup

#: When the writers were corrected (commit 7d27c068).
FIXED = '2027-01-01T09:08:07Z'


def _en(value) -> str:
    return str((value.get('en') if isinstance(value, dict) else value) or '')


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _severity(action) -> dict:
    severity = _dict(action.metadata).get('severity')
    return {severity: 6 - severity} if isinstance(severity, int) and 1 <= severity <= 5 else {}


def _titled(title: str, said: str):
    return lambda a: _en(a.action).startswith(title) and said in _en(a.description)


def _marked(key: str):
    return lambda a: bool(_dict(a.refs).get(key))


def _reported(action) -> bool:
    meta = _dict(action.metadata)
    return bool(meta.get('issue_type') and 'reporter' in meta and _dict(meta.get('context')).get('submitted_at'))


#: (who wrote it and the evidence, is it theirs, {old number: new number} or a function giving it)
WRITERS = (
    ('a failing hook (refs.hook_fault)', _marked('hook_fault'), {4: 1}),
    ('stock not applied (refs.stuck_stock)', _marked('stuck_stock'), {4: 1}),
    ('a cost set by an agent (refs.cost_log)', _marked('cost_log'), {3: 2}),
    ('negative inventory (title and description)', _titled('Negative inventory: ', ' went negative by '), {3: 2}),
    ('a price under its floor (title and description)', _titled('Below-margin price: ', '% margin, below the '), {1: 5}),
    ('the report audit (refs.alice)', lambda a: _dict(_dict(a.refs).get('alice')).get('audit_type') == 'report_quality', {2: 3}),
    ('a Small-Sting (metadata.type, severity)', lambda a: _dict(a.metadata).get('type') == 'small-sting', _severity),
    # Its list read 1 Low, 2 Medium, 3 High, 4 Critical; each goes to the number of the same name, Critical to Highest.
    ('the issue reporter (metadata.issue_type, reporter, context)', _reported, {1: 5, 2: 3, 3: 2, 4: 1}),
)


def sort_out(before_ms: int) -> tuple:
    """([(action, new, why)], [(action, why not)]): what to change, and what looks like a writer's and is left."""
    from apps.core.models import Action, Log
    change, leave = [], []
    for action in Action.objects.filter(dt_created__lt=before_ms).order_by('pk'):
        why, numbers = next(((why, n(action) if callable(n) else n) for why, theirs, n in WRITERS if theirs(action)), ('', {}))
        if not why:
            if action.project_name == 'Issues':
                leave.append((action, 'in the issue reporter\'s project, without what the reporter writes on an issue'))
            continue
        new = numbers.get(action.priority)
        if new == action.priority:
            continue
        if Log.objects.filter(model_name='action', record_id=action.pk, config__changes__has_key='priority').exists():
            leave.append((action, f'{why}: its priority was changed since'))
        elif new is None:
            leave.append((action, f'{why}: not a number this writer gave'))
        else:
            change.append((action, new, why))
    return change, leave


class Command(BaseCommand):
    help = 'Turn round the priority of demo Actions written with 1 as the lowest (reports only, unless --apply --backup <file>)'

    def add_arguments(self, parser):
        named_backup.add_arguments(parser)
        parser.add_argument('--before', default=FIXED, metavar='UTC TIME',
                            help=f'Only Actions made before this: when the corrected writers were installed here (default {FIXED})')

    def handle(self, *args, **options):
        apply = named_backup.asked_to_apply(self, options)
        from apps.core.services import data_set
        from apps.core.services.door import Actor
        from apps.core.services.save import save_record
        if not data_set.is_demo():
            raise CommandError(f'Nothing was changed: this runs on demo data only. {data_set.disagreement()}')
        try:
            before = datetime.fromisoformat(options['before'])
        except ValueError:
            raise CommandError(f"--before {options['before']!r} is not a time such as {FIXED}.")
        before = before if before.tzinfo else before.replace(tzinfo=timezone.utc)
        with transaction.atomic():
            change, leave = sort_out(int(before.timestamp() * 1000))
            for action, new, why in change:
                self.stdout.write(f'  Action {action.pk}: {action.priority} → {new}  {_en(action.action)[:60]!r}, by {why}')
                if apply:
                    save_record(Actor.system(source='command'), {'id': action.pk, 'priority': new}, model_key='action')
        for action, why in leave:
            self.stdout.write(f'  Left alone: Action {action.pk}, {action.priority}  {_en(action.action)[:60]!r}, {why}')
        self.stdout.write(f"{len(change)} Action(s) {'changed' if apply else 'would change'}, {len(leave)} left alone")
        if not apply:
            named_backup.say_how(self)
