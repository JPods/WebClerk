"""assess_finance_charges — this month's finance-charge invoices.

Usage:
    python manage.py assess_finance_charges                              # list who would be charged
    python manage.py assess_finance_charges --apply --by <login email>   # make and journalize them, as that person
    python manage.py assess_finance_charges --as-of 2026-09-30

Rules: company profile config.receivables (see apps/accounts/services/finance_charges.py).
"""
import json
from datetime import date

from django.core.management.base import BaseCommand

from apps.accounts.services.finance_charges import assess_finance_charges, finance_charges_due
from apps.core.services.door import Actor
from apps.core.services.named_login import named_login


class Command(BaseCommand):
    help = 'Assess monthly finance charges on past-due customer balances (lists them unless --apply)'

    def add_arguments(self, parser):
        parser.add_argument('--as-of', type=date.fromisoformat, default=None, help='Assessment date (YYYY-MM-DD, UTC)')
        parser.add_argument('--apply', action='store_true', help='Make the invoices; without it, list only')
        parser.add_argument('--by', default='', help='With --apply: the login email of the admin or superuser making them')

    def handle(self, *args, **options):
        if not options['apply']:
            self.stdout.write(json.dumps(finance_charges_due(options['as_of']), indent=2))
            return
        result = assess_finance_charges(Actor(user=named_login(options['by']), source='command'), options['as_of'])
        self.stdout.write(json.dumps(result, indent=2))
