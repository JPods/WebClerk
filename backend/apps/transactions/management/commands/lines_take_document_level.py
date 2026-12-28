"""
Give each line left at security_level 0 its document's level. Once.

From 2026-09-21 until a new line took its document's level (BaseLineCore.save), every new line
kept the column default, 0, which only an admin sees, while its document started at 1
(Bill, 2026-09-23). This brings those lines to where they would have started.

It lists by default and writes only with --apply. Only a line at 0 changes: a line at any other
level was given it. A document that is itself at 0 hides its lines with it; a few were made
outside the door and never got a new record's level. They are listed, and change only with
--documents as well, with their lines. It writes with queryset.update, so nothing but
security_level changes: no totals, stock, version or ledger.

    python manage.py lines_take_document_level                        # list
    python manage.py lines_take_document_level --apply --backup <file>                # the lines
    python manage.py lines_take_document_level --documents --apply --backup <file>    # and the documents at 0
"""
from django.apps import apps
from django.core.management.base import BaseCommand
from django.db import transaction

from apps.core.services import named_backup
from apps.core.services.access import new_record_level
from apps.transactions.models.base_line_model import BaseLineCore
from apps.transactions.services.line_level import document_field, give_document_level, lines_at_zero


class Command(BaseCommand):
    help = "Give each line at security_level 0 its document's level (lists by default)"

    def add_arguments(self, parser):
        named_backup.add_arguments(parser)
        parser.add_argument('--documents', action='store_true',
                            help="Also give each document at 0 a new record's level, and its lines with it")

    @transaction.atomic
    def handle(self, *args, **options):
        apply = named_backup.asked_to_apply(self, options)
        line_total = document_total = 0
        for model in apps.get_models():
            if not issubclass(model, BaseLineCore) or model._meta.proxy or not model._meta.managed:
                continue
            doc = document_field(model)
            documents = model._meta.get_field(doc).related_model.objects.filter(security_level=0).order_by('pk')
            held = list(documents.values_list('pk', flat=True))
            rows = lines_at_zero(model.objects)
            for doc_id, pk, level in rows:
                if level:
                    self.stdout.write(f'  {doc} {doc_id} line {pk}: 0 → {level}')
            for pk in held:
                count = sum(1 for doc_id, _pk, _level in rows if doc_id == pk)
                self.stdout.write(f'  {doc} {pk}: document at 0 → {new_record_level(doc)} with --documents, '
                                  f'its lines too ({count})')
            changing = sum(1 for _doc_id, _pk, level in rows if level or options['documents'])
            if changing:
                self.stdout.write(f'{model._meta.db_table}: {changing}')
            line_total += changing
            document_total += len(held)
            if apply:
                if options['documents']:
                    documents.update(security_level=new_record_level(doc))
                give_document_level(model.objects)

        lines = f"{line_total} line{'' if line_total == 1 else 's'}"
        docs = f"{document_total} document{'' if document_total == 1 else 's'} at 0"
        if options['documents']:
            what = f'{lines} and {docs}'
        else:
            what = lines
        left = f'; {docs} left' if document_total and not options['documents'] else ''
        if apply:
            self.stdout.write(self.style.SUCCESS(f'{what} changed{left}.'))
        else:
            self.stdout.write(f'Dry run: {what} would change{left}.')
            named_backup.say_how(self)
