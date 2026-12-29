"""Rebuild every invoice's AR ledger from the invoice (Bill: ledgers echo their primary records).

Before 2026-09-19 an invoice's ledger was written once, from the total at first save,
and never followed later changes; most demo invoices had none. This rebuilds each
invoice's ledger rows from invoice.totals and re-spreads received + adjusted, then
refreshes each customer's financial (including financial.summary). It closes the ledger-sync
Pendings an older version left open, those of invoices since deleted included. A row whose invoice, receipt or
cash is gone is removed (check_balances names each as ledger.no_record).

Usage:
    python manage.py rebuild_invoice_ledgers --dry-run
    python manage.py rebuild_invoice_ledgers
"""
from django.core.management.base import BaseCommand

from apps.core.models.pending import LEDGER_SYNC_PURPOSE, Pending
from apps.transactions.models import Invoice


class Command(BaseCommand):
    help = "Rebuild invoice AR ledgers from their invoices and refresh customer financials"

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true')

    @staticmethod
    def rows_with_no_record():
        """A row carries its record's value and has none of its own (Bill, 2026-12-29): with the record gone, it goes."""
        from django.db.models import Q
        from apps.accounts.models import Ledger
        from apps.transactions.models import Cash, Receipt
        return Ledger.objects.filter(
            (Q(model_name='invoice') & ~Q(invoice_id__in=Invoice.objects.values('pk')) & ~Q(parent_id__in=Invoice.objects.values('pk')))
            | (Q(model_name='receipt') & ~Q(parent_id__in=Receipt.objects.values('pk')))
            | (Q(model_name='cash') & ~Q(parent_id__in=Cash.objects.values('pk'))))

    def handle(self, *args, **opts):
        from apps.accounts.services.ledger_balance import on_invoice_save, update_org_balances
        from apps.orgs.models import OrgBase
        invoices = Invoice.objects.order_by('pk')
        customers = set()
        n = 0
        for inv in invoices:
            n += 1
            if inv.customer_id:
                customers.add(inv.customer_id)
            if not opts['dry_run']:
                on_invoice_save(inv, replace_ledgers=True)
        gone = self.rows_with_no_record()
        customers |= set(gone.exclude(org_id=None).values_list('org_id', flat=True))
        self.stdout.write(f"{'Would remove' if opts['dry_run'] else 'Removed'} {gone.count()} ledger rows whose record is gone")
        if not opts['dry_run']:
            gone.delete()
        for org in OrgBase.objects.filter(pk__in=customers):
            if not opts['dry_run']:
                update_org_balances(org)
        if not opts['dry_run']:         # each invoice closed its own; what is left names none that exists
            for pending in Pending.objects.filter(purpose=LEDGER_SYNC_PURPOSE, dt_processed=0):
                if not Invoice.objects.filter(pk=int(pending.record_id or 0)).exists():
                    pending.mark_processed()
        out_of_step = 0
        if not opts['dry_run']:
            for org in OrgBase.objects.filter(pk__in=customers).only('financial'):
                if not ((org.financial or {}).get('summary') or {}).get('in_step', True):
                    out_of_step += 1
                    self.stdout.write(f"  org {org.pk}: {(org.financial['summary'] or {}).get('mismatches')}")
        verb = 'Would rebuild' if opts['dry_run'] else 'Rebuilt'
        self.stdout.write(f"{verb} {n} invoice ledgers; {len(customers)} customers refreshed; {out_of_step} out of step")
