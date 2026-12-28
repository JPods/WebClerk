"""Put back what a forced seed took from a stored model definition, from the shipped bundle.

`seed_model_definitions --model action --force` (and contact) replaced the whole access section
with the default, on wc_demo, 2026-12-19: the five employee roles, rep and the portal roles lost
actions and contacts, with access.publish, help and the comments.* behaviors. The seed keeps them
now; this puts them back from settings-bundle.json: the roles, the sets those roles name, publish,
help and the four comments.* behaviors. The stored 'all' set is kept: it is the model's leaves as
they are now, and the bundle's may be older. Nothing else on the definition moves.

    manage.py restore_definition_access              # show the changes
    manage.py restore_definition_access --apply
"""
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.core.services import access
from apps.core.services import command_log

BUNDLE = Path(__file__).resolve().parents[4] / 'settings-bundle.json'
COMMENTS = ('comments.notes', 'comments.partner', 'comments.process', 'comments.public')
EMPLOYEES = ('accounting', 'sales', 'production', 'warehouse', 'support')
MY_WEEK = ('time_sheet', 'time_entry')


def restored(stored: dict, shipped: dict) -> dict:
    """The stored config with the shipped roles, their sets, publish, help and comments behaviors."""
    held, given = stored.get('access') or {}, shipped['access']
    sets = {**(held.get('sets') or {}), **{k: v for k, v in given['sets'].items() if k != 'all'}}
    return {**stored, 'help': shipped['help'],
            'access': {**held, 'sets': sets, 'roles': given['roles'], 'publish': given['publish']},
            'behaviors': {**(stored.get('behaviors') or {}), **{k: shipped['behaviors'][k] for k in COMMENTS}}}


def changes(before, after, path='') -> list:
    """(path, before, after) of everything that differs."""
    if isinstance(before, dict) and isinstance(after, dict):
        return [c for k in sorted(set(before) | set(after))
                for c in changes(before.get(k), after.get(k), f'{path}.{k}' if path else k)]
    return [] if before == after else [(path, before, after)]


def _short(value) -> str:
    if value is None:
        return 'nothing'
    if isinstance(value, list) and len(value) > 8:
        return f'{len(value)} entries'
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= 200 else text[:200] + ' …'


class Command(BaseCommand):
    help = "Put back the access, help and comments behaviors a forced seed removed (dry run unless --apply)."

    def add_arguments(self, parser):
        parser.add_argument('--model', action='append', help='A model key; repeat for more (default: action, contact).')
        parser.add_argument('--apply', action='store_true', help='Write the changes.')

    @command_log.logs_what_changed('core.Setting')
    def handle(self, *args, **options):
        from apps.core.models import Setting
        shipped = {s['parent_model']: s['config'] for s in json.loads(BUNDLE.read_text())['settings']
                   if s.get('purpose') == 'wc:model'}
        for model in options['model'] or ('action', 'contact'):
            if model not in shipped:
                raise CommandError(f'{BUNDLE.name} has no definition of {model}.')
            setting = Setting.objects.get(purpose='wc:model', parent_model=model)
            before = setting.config or {}
            after = restored(before, shipped[model])
            problems = access.validate_access(model, after['access'])
            if problems:
                raise CommandError(f'{model}: {problems}')
            found = changes(before, after)
            self.stdout.write(f'Setting {setting.pk} {setting.ida}: {len(found)} changes')
            self.stdout.write(f'  roles before: {", ".join(sorted((before.get("access") or {}).get("roles") or {}))}')
            self.stdout.write(f'  roles after:  {", ".join(sorted(after["access"]["roles"]))}')
            for path, was, now in found:
                self.stdout.write(f'  {path}: {_short(was)} -> {_short(now)}')
            if found and options['apply']:
                setting.config = after
                setting.save()
        access.clear_cache()
        self.stdout.write('Written.' if options['apply'] else 'Nothing written; --apply writes.')
        self._my_week()

    def _my_week(self):
        """A week is a time_sheet the person makes and fills: can the employee roles?"""
        self.stdout.write('My Week, by role:')
        for role in EMPLOYEES:
            lacks = [m for m in MY_WEEK if not (access.model_access(m).get(role) or {}).get('create')]
            self.stdout.write(f'  {role}: {"may not create " + ", ".join(lacks) if lacks else "can use it"}')
