"""Give existing documents the customer their parent belongs to (Bill, 2026-11-29).

Customers see their own published documents through refs.links.customer. New documents get
it at the save door and at upload; this brings existing ones to it. The parent decides
(apps/docs/services/document_owner.py). Nothing else on a document changes.

    manage.py stamp_document_customers           # report: how many, which parents
    manage.py stamp_document_customers --apply --backup <file>   # write refs.links.customer

The wc:model document Setting also needs the portal block: manage.py narrow_portal_access.
"""
from collections import Counter

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.core.services import named_backup


class Command(BaseCommand):
    help = "Stamp refs.links.customer on documents from their parent record (dry run unless --apply)."

    def add_arguments(self, parser):
        named_backup.add_arguments(parser)

    def handle(self, *args, **options):
        from apps.docs.models import Document
        from apps.docs.services import document_owner

        apply = named_backup.asked_to_apply(self, options)
        by_parent = Counter()
        published = 0
        changed = 0
        for doc in Document.objects.exclude(record_id__isnull=True).order_by('pk').iterator():
            if not document_owner.missing_customers(doc):
                continue
            changed += 1
            by_parent[doc.target_model or '?'] += 1
            if doc.confidential == document_owner.PUBLISHED and (doc.security_level or 0) > 0:
                published += 1
            if apply:
                with transaction.atomic():
                    document_owner.stamp(doc)
                    # A system stamp: refs only, version bumped, the door's hooks not re-run.
                    Document.objects.filter(pk=doc.pk).update(refs=doc.refs, version=doc.version + 1)
        verb = 'Stamped' if apply else 'Would stamp'
        self.stdout.write(f'{verb} {changed} document(s) with their customer; {published} of them are '
                          f'published (public, level above 0) and become visible to that customer.')
        for model, n in by_parent.most_common():
            self.stdout.write(f'  {model}: {n}')
        if not apply:
            named_backup.say_how(self)
        if changed:
            self.stdout.write('Then narrow_portal_access --apply for the block.')
