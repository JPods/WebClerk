"""Run Athena's pass over held documents (services/athena_pass.py): the same pass the schedule runs.

    manage.py athena_pass            # report: what her review would clear and reject
    manage.py athena_pass --apply --backup FILE    # clear or reject each, as the Athena login

No person clears a document; this runs Athena's review as Athena.
"""
from django.core.management.base import BaseCommand
from apps.core.services import named_backup


class Command(BaseCommand):
    help = "Athena's review of held documents (report unless --apply)."

    def add_arguments(self, parser):
        named_backup.add_arguments(parser)

    def handle(self, *args, **options):
        apply = named_backup.asked_to_apply(self, options)
        from apps.docs.services import athena_pass
        out = athena_pass.run(apply=apply)
        if not out['athena']:
            self.stdout.write(out['note'] + f" {out['waiting']} document(s) waiting.")
            return
        verb = '' if apply else 'would be '
        for row in out['cleared']:
            self.stdout.write(f"{verb}cleared  {row['id']} {row['name']}")
        for row in out['rejected']:
            self.stdout.write(f"{verb}rejected {row['id']} {row['name']}: {'; '.join(row['reasons'])}")
        for row in out['left']:
            self.stdout.write(f"left     {row['id']} {row['name']}: {row['why']}")
        for row in out['failed']:
            self.stdout.write(f"failed   {row['id']} {row['name']}: {row['error']}")
        self.stdout.write(f"{out['waiting']} waiting: {len(out['cleared'])} {verb}cleared, "
                          f"{len(out['rejected'])} {verb}rejected, {len(out['left'])} left, {len(out['failed'])} failed."
                          + ('' if apply else ' Run with --apply --backup <file> to do it.'))
