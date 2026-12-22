"""drop_time_history — delete every time entry and week sheet, and empty action.config.times.

    python manage.py drop_time_history                         # says what it would delete
    python manage.py drop_time_history --yes-drop-time-data    # deletes it

Bill, Q480: "We have no valid time history; it can be dropped and reentered in the new system."
Revision 6 keeps no time history, and a save that sends an action's whole config still holding
config.times is refused, so at deploy this follows migrate at once.

Demo, training and dev data only (core/services/data_set.py). Live data is refused unless
``--live`` is also given, and that is for the deploy alone, with Bill's explicit yes through the
lead (Q497).
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction


class Command(BaseCommand):
    help = 'Delete all time entries and week sheets, and empty action.config.times (Q480)'

    def add_arguments(self, parser):
        parser.add_argument('--yes-drop-time-data', action='store_true', dest='yes',
                            help='Delete it; without this the command only counts')
        parser.add_argument('--live', action='store_true',
                            help="Live data: only at deploy, with Bill's yes through the lead (Q497)")

    def handle(self, *args, **opts):
        from apps.core.models import Action
        from apps.core.services import data_set
        from apps.transactions.models import TimeEntry, TimeSheet
        kind = data_set.data_set_kind()
        entries, sheets = TimeEntry.objects.count(), TimeSheet.objects.count()
        clocked = Action.objects.filter(config__has_key='times')
        self.stdout.write(f'{kind} data: {entries} time entries, {sheets} week sheets, '
                          f'{clocked.count()} actions holding config.times.')
        if not opts['yes']:
            self.stdout.write('Nothing deleted. Add --yes-drop-time-data to delete it.')
            return
        if not data_set.is_disposable() and not opts['live']:
            raise CommandError(f'This is {kind} data. Time history is dropped on live data only at deploy, with '
                               "Bill's yes through the lead (Q497): add --live then.")
        with transaction.atomic():
            TimeEntry.objects.all().delete()
            TimeSheet.objects.all().delete()
            changed = 0
            for pk, config in clocked.values_list('pk', 'config'):
                Action.objects.filter(pk=pk).update(config={k: v for k, v in config.items() if k != 'times'})
                changed += 1
        self.stdout.write(self.style.SUCCESS(
            f'Deleted {entries} time entries and {sheets} week sheets; emptied config.times on {changed} actions.'))
