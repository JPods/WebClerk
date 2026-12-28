"""
Give stored records the JSON keys their model now expects and they lack.

For every model on BaseModel, each JSON field with a factory (JSON_DEFAULT_FACTORIES, collected through the
class hierarchy) gets the keys that are missing. It only ADDS keys. A value already there stays, and one of
the wrong type (text where a group belongs) is reported for a person, never replaced.

A document that is locked, journalized, released, complete, canceled, paid or voided is not touched, and
neither are its lines (defaults_sweep.kept_rows; L7b-030). Each row is locked and read again before it is
written, so a save made meanwhile is kept, and version and dt_modified move, so a form open on the record
meets the version check. A run that wrote leaves one Log row.

Usage:
    python manage.py ensure_model_defaults                  # report only
    python manage.py ensure_model_defaults --apply --backup FILE          # write
    python manage.py ensure_model_defaults --model=order
    python manage.py ensure_model_defaults --limit=100      # at most 100 records written per model
    python manage.py ensure_model_defaults --verbose

"""
import time

from django.apps import apps
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import F

from common.models import BaseModel
from apps.core.services import named_backup


def add_missing(existing, defaults: dict, path: str) -> tuple:
    """(value with the missing keys added, whether any was, the paths whose value has the wrong type)."""
    if existing is None:
        return defaults, True, []
    if not isinstance(defaults, dict):
        return existing, False, [] if isinstance(existing, type(defaults)) else [path]
    if not isinstance(existing, dict):
        return existing, False, [path]
    result, added, wrong = dict(existing), False, []
    for key, default in defaults.items():
        if key not in result:
            result[key], added = default, True
        elif isinstance(default, dict) and result[key] is not None:
            result[key], more, bad = add_missing(result[key], default, f'{path}.{key}')
            added, wrong = added or more, wrong + bad
    return result, added, wrong


def collect_json_factories_for_model(model_class):
    """
    Collect JSON_DEFAULT_FACTORIES from the model's MRO.
    Returns dict mapping field_name -> factory_function.
    
    Works like BaseModel._collect_json_default_factories() but at class level.
    """
    factories = {}
    # Walk MRO in reverse so child classes override parent factories
    for cls in reversed(model_class.__mro__):
        class_factories = getattr(cls, 'JSON_DEFAULT_FACTORIES', None)
        if class_factories and isinstance(class_factories, dict):
            factories.update(class_factories)
    return factories


class Command(BaseCommand):
    help = "Add the missing JSON keys to stored records. Reports only; --apply writes."

    def add_arguments(self, parser):
        named_backup.add_arguments(parser)
        parser.add_argument('--model', type=str, help='Only this model (e.g. order, invoice)')
        parser.add_argument('--limit', type=int, default=0, help='At most this many records written per model (0: all)')
        parser.add_argument('--verbose', action='store_true', help='Name each record')

    def handle(self, *args, **options):
        apply = named_backup.asked_to_apply(self, options)
        self.fill(apply=apply, model=options.get('model'), limit=options['limit'], verbose=options['verbose'])

    def fill(self, *, apply: bool, model=None, limit: int = 0, verbose: bool = False):
        """The work. The daily task runs this with no backup named: it only adds keys, and logs what it added."""
        from apps.core.models.log import Log
        wanted = (model or '').lower()
        models = [m for m in apps.get_models() if issubclass(m, BaseModel) and wanted in ('', m._meta.model_name)]
        if wanted and not models:
            raise CommandError(f'{wanted} is not a model this command keeps.')
        filled, kept, wrong = {}, {}, {}
        for model in models:
            names = {f.name for f in model._meta.concrete_fields}
            factories = {k: v for k, v in collect_json_factories_for_model(model).items() if k in names}
            if factories:
                self._model(model, factories, apply, limit, verbose, filled, kept, wrong)
        for label, count in filled.items():
            self.stdout.write(f"{label}: {count} {'filled' if apply else 'would be filled'}")
        for label, count in kept.items():
            self.stdout.write(f'{label}: {count} left as they are (a locked, posted or finished document, or its line)')
        for where, ids in wrong.items():
            self.stdout.write(self.style.WARNING(f'{where}: wrong type on {len(ids)} record(s), not changed: {ids[:20]}'))
        if apply and filled:
            Log.write('alice', 'model_defaults', changes={
                'filled': filled, 'kept': kept, 'wrong_type': {k: {'count': len(v), 'ids': v[:20]} for k, v in wrong.items()}})
        self.stdout.write(f"{'COMPLETE' if apply else 'REPORT ONLY (add --apply --backup <file> to write)'}: {sum(filled.values())} record(s)")

    def _model(self, model, factories, apply, limit, verbose, filled, kept, wrong):
        from apps.core.services.defaults_sweep import kept_rows
        label = model._meta.model_name
        done = 0
        finished = kept_rows(model)
        finished = set(finished.values_list('pk', flat=True)) if finished is not None else set()
        for obj in model._base_manager.only('pk', *factories).order_by('pk').iterator(chunk_size=500):
            values, bad = self._missing(obj, factories)
            for path in bad:
                wrong.setdefault(f'{label}.{path}', []).append(obj.pk)
            if not values:
                continue
            if obj.pk in finished:
                kept[label] = kept.get(label, 0) + 1
                continue
            if limit and done >= limit:
                break
            if apply and not self._write(model, obj.pk, factories):
                continue
            done += 1
            filled[label] = filled.get(label, 0) + 1
            if verbose:
                self.stdout.write(f"  {label} {obj.pk}: {', '.join(sorted(values))}")

    @staticmethod
    def _missing(obj, factories) -> tuple:
        values, wrong = {}, []
        for name, factory in factories.items():
            value, added, bad = add_missing(getattr(obj, name), factory(), name)
            wrong += bad
            if added:
                values[name] = value
        return values, wrong

    def _write(self, model, pk, factories) -> bool:
        """Read the row again under its lock and add what it still lacks; False when nothing is left to add,
        it is gone, or it was locked, posted or finished meanwhile."""
        from apps.core.services.defaults_sweep import kept_rows
        with transaction.atomic():
            obj = model._base_manager.select_for_update(of=('self',)).filter(pk=pk).first()
            if obj is None:
                return False
            finished = kept_rows(model)
            if finished is not None and finished.filter(pk=pk).exists():
                return False
            values, _ = self._missing(obj, factories)
            if values:
                model._base_manager.filter(pk=pk).update(
                    version=F('version') + 1, dt_modified=int(time.time() * 1000), **values)
            return bool(values)
