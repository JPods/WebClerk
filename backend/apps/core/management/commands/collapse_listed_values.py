"""Move stored values that are a second word for a listed state onto the listed word (the lead's
ruling, 2026-11-29: one word per state).

    manage.py collapse_listed_values            # report: the rows that would move
    manage.py collapse_listed_values --apply --backup FILE    # move them, each through the save door

Every save is the system actor's (source collapse_listed_values), so each change is in the audit Log.
"""
from __future__ import annotations

from django.core.management.base import BaseCommand
from apps.core.services import named_backup

#: (model, field, the second word, the listed word)
COLLAPSES = (
    ('action', 'status', 'planned', 'open'),
    ('action', 'kanban_column', 'todo', 'Backlog'),
    ('sync_bundle', 'direction', 'outbound', 'push'),
    ('sync_bundle', 'direction', 'inbound', 'pull'),
    ('sync_bundle', 'status', 'ok', 'success'),
    ('sync_bundle', 'status', 'exported', 'success'),
    ('email', 'purpose', 'primary', 'work'),
)


class Command(BaseCommand):
    help = 'Move second words for a listed state onto the listed word (report unless --apply).'

    def add_arguments(self, parser):
        named_backup.add_arguments(parser)

    def handle(self, *args, **options):
        apply = named_backup.asked_to_apply(self, options)
        from apps.core.services.door import Actor, resolve_model
        from apps.core.services.save import save_record
        actor = Actor.system(source='collapse_listed_values')
        total = 0
        for model, field, old, new in COLLAPSES:
            cls = resolve_model(model)[0]
            rows = list(cls.objects.filter(**{field: old}).values_list('pk', flat=True))
            if not rows:
                continue
            total += len(rows)
            self.stdout.write(f"{model}.{field} {old!r} -> {new!r}: {len(rows)} row(s) {rows[:20]}")
            if apply:
                for pk in rows:
                    save_record(actor, {field: new}, model_key=model, record_id=pk)
        if not total:
            self.stdout.write('Nothing to move.')
        elif not apply:
            self.stdout.write(f'{total} row(s). Run with --apply --backup <file> to move them.')
        else:
            self.stdout.write(self.style.SUCCESS(f'Moved {total} row(s).'))
