"""expire_connections — the Connections past their end date (apps/sync/services/connection_sunset.py).

    python manage.py expire_connections            # show them; changes nothing
    python manage.py expire_connections --apply    # what the nightly task does: switch off the
                                                   # expired ones and tell the system administrator
"""
from django.core.management.base import BaseCommand
from apps.core.services import command_log

LABELS = {'expired': 'Expired', 'no_sunset': 'No end date (never switched off; set config.sunset)',
          'unreadable': 'End date cannot be read', 'current': 'Current'}


class Command(BaseCommand):
    help = 'Show Connections by end date; --apply switches off the expired ones and tells the owner'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Switch off the expired Connections')

    @command_log.logs_what_changed('sync.Connection')
    def handle(self, *args, **options):
        from apps.sync.services import connection_sunset
        for key, connections in connection_sunset.audit().items():
            self.stdout.write(f'{LABELS[key]}: {len(connections)}')
            for c in connections:
                config = c.config if isinstance(c.config, dict) else {}
                self.stdout.write(f"  [{c.pk}] {c.name}  {config.get('sunset') or config.get('sunset_date') or ''}")
        if options['apply']:
            out = connection_sunset.run()
            self.stdout.write(f"Switched off: {out['switched_off'] or 'none'}; Action: {out['action'] or 'none'}")
