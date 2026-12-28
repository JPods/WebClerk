"""Supplier documents an earlier catalog import copied into the image library (Bill, 2026-11-29).

    manage.py catalog_document_copies            # report: every copy under images/item/<ida>/documents/
    manage.py catalog_document_copies --apply --backup FILE    # remove them; each item keeps its supplier link

The import no longer copies supplier files: the link stays on the item and nothing is served. A
copy left from before is a file Athena never reviewed, and with DEBUG on MEDIA_ROOT is served
to anyone. --apply removes the copies and drops the stored path from the item's
metadata.documents entry, marking it external; item images are not touched.
"""
from __future__ import annotations

import os

from django.core.management.base import BaseCommand
from apps.core.services import named_backup


class Command(BaseCommand):
    help = 'List supplier document copies in the image library (report unless --apply removes them).'

    def add_arguments(self, parser):
        named_backup.add_arguments(parser)

    def handle(self, *args, **options):
        apply = named_backup.asked_to_apply(self, options)
        from apps.core.services.image_import import stored_copies
        copies = stored_copies()
        for c in copies:
            self.stdout.write(f"{c['ida']}: {c['path']} ({c['size']} bytes)")
        if not copies:
            self.stdout.write('No supplier document copies in the image library.')
            return
        total = sum(c['size'] for c in copies)
        if not apply:
            self.stdout.write(f'{len(copies)} copy(ies), {total} bytes. Run with --apply --backup <file> to remove them.')
            return
        from apps.products.models import Item
        for c in copies:
            os.remove(c['path'])
        for ida in sorted({c['ida'] for c in copies}):
            item = Item.objects.filter(ida=ida).first()
            meta = dict(item.metadata or {}) if item else {}
            if not meta.get('documents'):
                continue
            meta['documents'] = [{**{k: v for k, v in d.items() if k != 'path'}, 'external': True}
                                 for d in meta['documents']]
            Item.objects.filter(pk=item.pk).update(metadata=meta)
        for c in copies:
            d = os.path.dirname(c['path'])
            while d.endswith('documents') or os.path.basename(os.path.dirname(d)) == 'documents':
                if os.listdir(d):
                    break
                os.rmdir(d)
                d = os.path.dirname(d)
        self.stdout.write(self.style.SUCCESS(f'Removed {len(copies)} copy(ies), {total} bytes.'))
