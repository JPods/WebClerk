"""recompute_item_margin: set every item's margin_pct from the one formula (price_resolver).

Item.save sets margin_pct; this is for items saved before 2026-11-05 or after a change to the
company's cost basis.

    manage.py recompute_item_margin                             # counts what would change
    manage.py recompute_item_margin --apply --backup <file>     # writes margin_pct, nothing else
"""
from django.core.management.base import BaseCommand
from django.db import transaction

from apps.core.services import named_backup
from apps.products.models import Item
from apps.products.services.price_resolver import resolve_cost


class Command(BaseCommand):
    help = "Set every item's margin_pct from price_resolver.resolve_cost (reports only, unless --apply --backup <file>)"

    def add_arguments(self, parser):
        named_backup.add_arguments(parser)

    @transaction.atomic
    def handle(self, *args, **options):
        apply = named_backup.asked_to_apply(self, options)
        total = changed = 0
        for item in Item.objects.order_by('pk').iterator():
            total += 1
            margin = resolve_cost(item).margin_pct
            stored = Item._meta.get_field('margin_pct')
            rounded = None if margin is None else round(margin, stored.decimal_places)
            if rounded == item.margin_pct:
                continue
            changed += 1
            self.stdout.write(f'  item {item.pk} {item.ida}: {item.margin_pct} → {rounded}')
            if apply:
                Item.objects.filter(pk=item.pk).update(margin_pct=rounded)
        self.stdout.write(f"{changed} of {total} item(s) {'recomputed' if apply else 'would change'}")
        if not apply:
            named_backup.say_how(self)
