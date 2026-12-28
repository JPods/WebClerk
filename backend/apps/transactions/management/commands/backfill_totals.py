"""Recalculate the totals of documents whose totals are empty or missing, from their lines.

    manage.py backfill_totals                                     # lists each document, old total → new
    manage.py backfill_totals --model invoice
    manage.py backfill_totals --all                               # every document, not just the empty ones
    manage.py backfill_totals [...] --apply --backup <file>       # writes them

A document posted to the journal keeps the totals it was posted with: it is listed and skipped.
One that cannot be calculated is listed with the reason, the rest go on, and the command ends in an error.
"""
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q

from apps.core.services import named_backup
from apps.transactions.models import Invoice, Order, Purchase, Quote, WorkOrder

MODEL_MAP = {
    'invoice': Invoice,
    'order': Order,
    'quote': Quote,
    'purchase': Purchase,
    'workorder': WorkOrder,
}


class Command(BaseCommand):
    help = ('Recalculate totals for documents with empty or missing totals '
            '(reports only, unless --apply --backup <file>)')

    def add_arguments(self, parser):
        named_backup.add_arguments(parser)
        parser.add_argument('--model', choices=list(MODEL_MAP), help='Only this model (e.g. --model invoice)')
        parser.add_argument('--all', action='store_true',
                            help='Every document, not just those with empty totals')

    def handle(self, *args, **options):
        from apps.core.services.door import Refused
        from apps.transactions.models.base_transaction_model import JournalizedLockError
        from apps.transactions.services.pricing.totals_compute import compute_totals
        apply = named_backup.asked_to_apply(self, options)
        done, refused = 0, []
        for model in ([MODEL_MAP[options['model']]] if options['model'] else MODEL_MAP.values()):
            rows = model.objects.order_by('pk')
            if not options['all']:
                rows = rows.filter(Q(totals__isnull=True) | Q(totals={}) | Q(totals__total=0))
            for record in rows:
                name, old = f'{model.__name__} #{record.pk}', (record.totals or {}).get('total')
                if getattr(record, 'dt_journaled', 0):
                    self.stdout.write(f'  {name}: posted, keeps its totals (total {old})')
                    continue
                try:
                    if apply:
                        record.update_sell_cost_totals()
                        new = record.totals['total']
                    else:
                        new = compute_totals(record, record.lines.all(), model._meta.model_name)['totals']['total']
                except JournalizedLockError as exc:              # posted since it was read
                    self.stdout.write(self.style.WARNING(f'  {name}: skipped, {exc}'))
                    continue
                except Refused as exc:
                    refused.append(name)
                    self.stdout.write(self.style.ERROR(f'  {name}: not recalculated: {exc}'))
                    continue
                self.stdout.write(f'  {name}: total {old} → {new}')
                done += 1
        self.stdout.write(f"{done} document(s) {'recalculated' if apply else 'would be recalculated'}")
        if not apply:
            named_backup.say_how(self)
        if refused:
            raise CommandError(f"{len(refused)} document(s) need a person, for the reason beside each: {', '.join(refused)}")
