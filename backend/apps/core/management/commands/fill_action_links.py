"""Write the action display summary on links made before it existed, once (Bill, 2026-11-27).

A record's refs.links.action[] carries {id, action, assigned_to, dt_deadline, status}, next action first
(apps/core/services/action_summary). Links written before that hold {id} only. From then on the
save door keeps them; this fills the ones already there.

    manage.py fill_action_links            # lists what it would change
    manage.py fill_action_links --apply    # writes them (version bumped, as a link side is)
"""
from django.apps import apps
from django.db import DEFAULT_DB_ALIAS, connection, router
from django.core.management.base import BaseCommand


def models_with_refs():
    """The commerce database's models that carry links: concrete, with a table here (another
    database's, and a model registered without a table, are not linked)."""
    tables = set(connection.introspection.table_names())
    return [m for m in apps.get_models()
            if not m._meta.abstract and not m._meta.proxy and router.db_for_read(m) in (None, DEFAULT_DB_ALIAS)
            and m._meta.db_table in tables and any(f.name == 'refs' for f in m._meta.concrete_fields)]


class Command(BaseCommand):
    help = "Fill the action display summary on existing refs.links.action[] entries."

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Write them; without it, only list.')

    def handle(self, *args, **opts):
        from django.db import transaction
        from apps.core.services import action_summary

        stale = []
        for model_cls in models_with_refs():
            rows = model_cls.objects.filter(refs__links__has_key=action_summary.KEY).values('pk', 'refs')
            for row in rows.order_by('pk'):
                refs = row['refs'] if isinstance(row['refs'], dict) else {}
                if action_summary.filled(refs) != refs:
                    stale.append((model_cls, row['pk']))
                    listed = refs['links'][action_summary.KEY]
                    self.stdout.write(f"{model_cls._meta.model_name} #{row['pk']}: "
                                      f"{len(listed) if isinstance(listed, list) else 0} action link(s) to fill")
        if not opts['apply']:
            self.stdout.write(f"{len(stale)} to fill. Run with --apply to write them.")
            return
        written = 0
        for model_cls, pk in stale:
            with transaction.atomic():
                written += action_summary.rewrite(model_cls, pk)
        self.stdout.write(f"{written} of {len(stale)} filled.")
