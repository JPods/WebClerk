"""Rebuild every payable's AP ledger from its receipt (Bill: AP works just as AR does).

A receipt is the vendor's bill. Its ledger rows carry a due date from the purchase's
terms and the balance still owed, so AP has the same water level AR has.

Usage:
    python manage.py rebuild_payable_ledgers                             # says what it would rebuild
    python manage.py rebuild_payable_ledgers --apply --backup <pg_dump>  # rebuilds
"""
from django.core.management.base import BaseCommand

from apps.core.services import named_backup
from apps.transactions.models import Receipt


class Command(BaseCommand):
    help = "Rebuild AP ledgers from receipts and refresh vendor financials (says what it would do unless --apply)"

    def add_arguments(self, parser):
        named_backup.add_arguments(parser)

    def handle(self, *args, **opts):
        apply = named_backup.asked_to_apply(self, opts)
        from apps.accounts.services.ledger_balance import on_receipt_save
        from apps.orgs.models import OrgBase
        vendors = set(Receipt.objects.filter(vendor_id__isnull=False).values_list('vendor_id', flat=True))
        n = Receipt.objects.count()
        if not apply:
            self.stdout.write(f"Would rebuild {n} payable ledger(s) of {len(vendors)} vendor(s).")
            named_backup.say_how(self)
            return
        for receipt in Receipt.objects.order_by('pk'):
            on_receipt_save(receipt)               # the vendor's stored balance follows it
        out_of_step = 0
        for org in OrgBase.objects.filter(pk__in=vendors).only('financial').order_by('pk'):
            summary = (org.financial or {}).get('summary') or {}
            if not summary.get('in_step', True):
                out_of_step += 1
                self.stdout.write(f"  vendor {org.pk}: {summary.get('mismatches')}")
        self.stdout.write(f"Rebuilt {n} payable ledger(s); {len(vendors)} vendor(s) refreshed; {out_of_step} out of step")
