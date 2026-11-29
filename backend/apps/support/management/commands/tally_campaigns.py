"""Count again what each campaign brought in (apps/support/services/campaigns.tally).

    manage.py tally_campaigns            # every campaign
    manage.py tally_campaigns --id 4 7   # these

A campaign's tally is also counted on each save of it. Run this after documents change, or on a
schedule, so a list of campaigns reads current figures (campaign.tally.dt_tallied says when).
"""
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Count each campaign's leads, customers, orders and invoices again."

    def add_arguments(self, parser):
        parser.add_argument('--id', type=int, nargs='*', help='Only these campaigns')

    def handle(self, *args, **opts):
        from apps.support.services import campaigns
        count = campaigns.recount_all(opts.get('id'))
        self.stdout.write(f'{count} campaign(s) tallied.')
