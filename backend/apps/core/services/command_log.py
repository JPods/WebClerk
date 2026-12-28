"""A shell command that changes settings, layouts, access lists or Connections logs what it changed (Bill,
2026-12-28, Q796: "yes to business records. We should log changes to the others."). A command that changes
business records asks for a named backup instead (named_backup).

    @command_log.logs_what_changed('core.Setting')
    def handle(self, *args, **options):

One Log per row written: purpose audit, action command_applied, named for the command, with the shell's own user
and, for each path that changed, what was there and what is there now. The row and its Log are written together
or not at all. A bare run, without --apply, logs nothing.
"""
from __future__ import annotations

import functools
import getpass

from django.apps import apps
from django.db import transaction

#: What of a row is compared. The rest (dates, version) follows from these.
FIELDS = ('name', 'ida', 'purpose', 'parent_model', 'role', 'is_active', 'status', 'security_level', 'config')


def logs_what_changed(*labels: str):
    def wrap(handle):
        @functools.wraps(handle)
        def logged(self, *args, **options):
            if not options.get('apply'):
                return handle(self, *args, **options)
            with transaction.atomic():
                before = {label: _rows(label) for label in labels}
                out = handle(self, *args, **options)
                for label in labels:
                    _write(handle.__module__.rsplit('.', 1)[-1], label, before[label], _rows(label))
            return out
        return logged
    return wrap


def _rows(label: str) -> dict:
    Model = apps.get_model(label)
    names = [f for f in FIELDS if any(c.name == f for c in Model._meta.concrete_fields)]
    return {row.pop('id'): row for row in Model._base_manager.order_by('pk').values('id', *names)}


def _write(command: str, label: str, before: dict, after: dict) -> None:
    from apps.core.models.log import Log
    for pk in sorted({*before, *after}):
        changes = changed_paths(before.get(pk), after.get(pk))
        if changes:
            Log.write('audit', 'command_applied', model_name=label.rsplit('.', 1)[-1].lower(), record_id=pk,
                      name=command, changes=changes,
                      details={'command': command, 'shell_user': getpass.getuser()})


def changed_paths(old, new, path: str = '') -> dict:
    """{path: {old, new}}, each at the deepest group that both sides have. Of a list of names, what was added
    and what was removed. A value under a credential's name is not repeated."""
    from apps.core.signals.access_signals import CREDENTIAL_KEY
    if old == new:
        return {}
    if isinstance(old, dict) and isinstance(new, dict):
        out = {}
        for key in sorted({*old, *new}, key=str):
            out.update(changed_paths(old.get(key), new.get(key), f'{path}.{key}' if path else str(key)))
        return out
    if CREDENTIAL_KEY.search(path.rsplit('.', 1)[-1]):
        return {path: {'changed': True}}
    if all(isinstance(v, list) and all(isinstance(x, str) for x in v) for v in (old, new)):
        added, removed = [x for x in new if x not in old], [x for x in old if x not in new]
        if added or removed:
            return {path: {'added': added, 'removed': removed}}
    return {path or 'row': {'old': old, 'new': new}}
