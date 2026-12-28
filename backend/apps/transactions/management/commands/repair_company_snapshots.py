"""repair_company_snapshots — make each document's ``company`` name the customer or vendor it is for.

    manage.py repair_company_snapshots                             # says what is stale; changes nothing
    manage.py repair_company_snapshots --apply --backup <pg_dump>  # write, after a backup that exists

A document's ``company`` {id, ida, name, is_individual} is taken from its customer (its vendor, on a purchase or
receipt) at every save, a posted document's too: the journal lock holds its totals, not its party. The demo data's
companies were given invented names with no save of their documents, so a document's own bill-to said one company
and the Add cash heading, which reads ``company.name``, another (D2). The shipped bundle is corrected in the
file; this corrects a database that was loaded from it before.

Demo, training and dev data only: a real company's old document may name its customer as it was then.
Only ``company`` is written: no total, ledger row or stock moves, so the balances stay as they are.
"""
import os

from django.apps import apps
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction


def stale_documents():
    """(document, what ``company`` should say) for each that says something else."""
    from apps.transactions.models.base_transaction_model import TransactionBaseModel
    for Model in apps.get_app_config('transactions').get_models():
        if issubclass(Model, TransactionBaseModel):
            for doc in Model.objects.select_related('customer', 'vendor').order_by('pk'):
                identity = doc.company_identity()
                if identity and doc.company != identity:
                    yield doc, identity


class Command(BaseCommand):
    help = "Make each demo document's company the customer or vendor it is for (dry run unless --apply --backup <file>)."

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Write the repair.')
        parser.add_argument('--backup', help='The pg_dump taken first; required with --apply.')

    def handle(self, *args, **options):
        from apps.core.services import data_set
        data_set.require_disposable("rewrite the company named on documents")
        stale = list(stale_documents())
        self.stdout.write(f'Documents whose company is not the one they are for: {len(stale)}')
        for doc, identity in stale:
            was = doc.company if isinstance(doc.company, dict) else {}
            self.stdout.write(f"  {doc._meta.model_name} {doc.pk} {doc.ida}: {was.get('name')!r} ({was.get('ida')!r}) "
                              f"-> {identity['name']!r} ({identity['ida']!r})")
        if not options['apply']:
            self.stdout.write('Dry run — pass --apply --backup <pg_dump file> to write.')
            return
        backup = options.get('backup')
        if not backup or not os.path.isfile(backup):
            raise CommandError('--apply needs --backup <file>: the pg_dump taken before this data change (Bill: back up first).')
        with transaction.atomic():
            for doc, identity in stale:
                type(doc).objects.filter(pk=doc.pk).update(company=identity)
        self.stdout.write(self.style.SUCCESS(f'Applied: {len(stale)} documents repaired; backup {backup}'))
