"""Write the action display summary on links made before it existed, once (Bill, 2026-11-27).

A record's refs.links.action[] carries {id, action, assigned_to, dt_deadline, status}, next action first
(apps/core/services/action_summary). Links written before that hold {id} only. From then on the
save door keeps them; this fills the ones already there.

    manage.py fill_action_links            # lists what it would change
    manage.py fill_action_links --apply --backup FILE    # writes them (version bumped, as a link side is)
"""
from django.core.management.base import BaseCommand

from apps.core.services.links_sync import models_with_refs
from apps.core.services import named_backup


class Command(BaseCommand):
    help = "Fill the action display summary on existing refs.links.action[] entries."

    def add_arguments(self, parser):
        named_backup.add_arguments(parser)

    def handle(self, *args, **opts):
        apply = named_backup.asked_to_apply(self, opts)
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
        if not apply:
            self.stdout.write(f"{len(stale)} to fill. Run with --apply --backup <file> to write them.")
            return
        written = 0
        for model_cls, pk in stale:
            with transaction.atomic():
                written += action_summary.rewrite(model_cls, pk)
        self.stdout.write(f"{written} of {len(stale)} filled.")
