"""
Give each line left at security_level 0 its document's level. Once.

From 2026-09-21 until a new line took its document's level (BaseLineCore.save), every new line
kept the column default, 0, which only an admin sees, while its document started at 1
(Bill, 2026-09-23). This brings those lines to where they would have started.

It lists by default and writes only with --apply. Only a line at 0 changes: a line at any other
level was given it. A document that is itself at 0 is named and left, lines and all: what level
it should have is not this command's to say. It writes with queryset.update, so nothing but
security_level changes: no totals, stock, version or ledger.

    python manage.py lines_take_document_level            # list
    python manage.py lines_take_document_level --apply
"""
from django.apps import apps
from django.core.management.base import BaseCommand
from django.db import transaction

from apps.transactions.models.base_line_model import BaseLineCore


def _document_field(line_model) -> str:
    """The line's foreign key to its document: the model is named for it (orderline → order)."""
    return line_model._meta.model_name.removesuffix('line')


class Command(BaseCommand):
    help = "Give each line at security_level 0 its document's level (lists by default)"

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Write; without it, list only')

    @transaction.atomic
    def handle(self, *args, **options):
        total, held = 0, 0
        for model in apps.get_models():
            if not issubclass(model, BaseLineCore) or model._meta.proxy or not model._meta.managed:
                continue
            doc = _document_field(model)
            rows = list(model.objects.filter(security_level=0).order_by(f'{doc}_id', 'pk')
                        .values_list(f'{doc}_id', 'pk', f'{doc}__security_level'))
            by_level = {}
            for doc_id, pk, level in rows:
                if level:
                    by_level.setdefault(level, []).append(pk)
                    self.stdout.write(f'  {doc} {doc_id} line {pk}: 0 → {level}')
                else:
                    held += 1
                    self.stdout.write(f'  {doc} {doc_id} line {pk}: left, its document is at 0')
            count = sum(len(pks) for pks in by_level.values())
            total += count
            if count:
                self.stdout.write(f'{model._meta.db_table}: {count}')
            if options['apply']:
                for level, pks in by_level.items():
                    model.objects.filter(pk__in=pks, security_level=0).update(security_level=level)

        lines = f"{total} line{'' if total == 1 else 's'}"
        left = f'; {held} left in documents at 0' if held else ''
        if options['apply']:
            self.stdout.write(self.style.SUCCESS(f"{lines} given their document's level{left}."))
        else:
            self.stdout.write(f'Dry run: {lines} would change{left}. Add --apply to write.')
