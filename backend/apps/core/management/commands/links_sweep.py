"""Run Alice's sweep now (apps/core/services/links_sync.sweep): copies of changed records rewritten.

    manage.py links_sweep            # only when load is low, as the 10-minute task does
    manage.py links_sweep --force    # now, whatever the load
"""
import json

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Refresh refs.links copies of records on Alice's stack."

    def add_arguments(self, parser):
        parser.add_argument('--force', action='store_true', help='Run whatever the load')
        parser.add_argument('--limit', type=int, default=None, help='Entries to take (default SWEEP_LIMIT)')

    def handle(self, *args, **opts):
        from apps.core.services import links_sync
        kwargs = {'force': opts['force'], 'why': 'manage.py links_sweep'}
        if opts['limit']:
            kwargs['limit'] = opts['limit']
        self.stdout.write(json.dumps(links_sync.sweep(**kwargs), indent=1))
