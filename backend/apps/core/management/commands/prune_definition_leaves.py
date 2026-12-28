"""Remove leaves a model no longer has from its definition's access lists (2026-11-30).

    manage.py prune_definition_leaves serial config.vendor_id config.purchase_id config.purchase_line_ref
    manage.py prune_definition_leaves serial config.vendor_id ... --apply

Report first: every list under config.access (sets, each role's view and edit) that names one of
the leaves. --apply saves config.access without them, through the save door as the system actor
(one save, so the audit Log has the change). Nothing else in the definition is touched.
"""
from __future__ import annotations

import copy

from django.core.management.base import BaseCommand, CommandError
from apps.core.services import command_log


def _prune(node, gone: set, path: str, found: list):
    if isinstance(node, dict):
        return {k: _prune(v, gone, f'{path}.{k}', found) for k, v in node.items()}
    if isinstance(node, list):
        hits = [x for x in node if isinstance(x, str) and x in gone]
        if hits:
            found.append((path, hits, len(node)))
        return [_prune(x, gone, path, found) for x in node if not (isinstance(x, str) and x in gone)]
    return node


class Command(BaseCommand):
    help = "Remove dead leaves from a model definition's access lists (report unless --apply)."

    def add_arguments(self, parser):
        parser.add_argument('model')
        parser.add_argument('leaves', nargs='+')
        parser.add_argument('--apply', action='store_true')

    @command_log.logs_what_changed('core.Setting')
    def handle(self, *args, **options):
        from apps.core.models import Setting
        from apps.core.services.door import Actor
        from apps.core.services.save import save_record
        setting = Setting.objects.filter(purpose='wc:model', parent_model=options['model']).first()
        if setting is None:
            raise CommandError(f"No definition for {options['model']}.")
        access = copy.deepcopy((setting.config or {}).get('access') or {})
        found: list = []
        pruned = _prune(access, set(options['leaves']), 'config.access', found)
        for path, hits, size in found:
            self.stdout.write(f'Setting {setting.pk} {path}: {", ".join(hits)} (of {size})')
        if not found:
            self.stdout.write('None of those leaves is named.')
            return
        if not options['apply']:
            self.stdout.write('Run with --apply to remove them.')
            return
        save_record(Actor.system(source='prune_definition_leaves'), {'config.access': pruned},
                    model_key='setting', record_id=setting.pk, expected_version=setting.version)
        self.stdout.write(self.style.SUCCESS(f'Removed from {len(found)} list(s).'))
