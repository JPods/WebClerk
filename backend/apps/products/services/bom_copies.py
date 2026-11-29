"""A bill of material line names its parent and child items by ida and description, copied
from the items so a list reads without loading them (Bill, 2026-11-28: "BOM.list need the
parent_description").

Nothing kept these: seeds wrote the child's and left the parent's empty. One writer each way:
the line takes them on save (take_item_copies), and an item whose ida or description changes
carries it to its lines (follow_item).
"""
from __future__ import annotations

from django.db.models import F

COPIES = (('parent_item', 'parent_ida', 'parent_description'),
          ('child_item', 'child_ida', 'child_description'))


def _of(item):
    return (item.ida or '')[:120], (item.description or item.name or '')[:255]


def take_item_copies(line, kwargs: dict) -> None:
    """Before a line saves: its four copied fields become its items'. A partial save writes them too."""
    changed = []
    for fk, ida_field, description_field in COPIES:
        item = getattr(line, fk, None) if getattr(line, f'{fk}_id', None) else None
        if item is None:
            continue
        for field, value in zip((ida_field, description_field), _of(item)):
            if getattr(line, field) != value:
                setattr(line, field, value)
                changed.append(field)
    fields = kwargs.get('update_fields')
    if changed and fields is not None:
        kwargs['update_fields'] = [*fields, *(f for f in changed if f not in fields)]


def follow_item(item) -> int:
    """Carry an item's ida and description to the lines it is parent or child of; rows changed."""
    if not item.pk:
        return 0
    from apps.products.models import BillOfMaterial
    ida, description = _of(item)
    changed = 0
    for fk, ida_field, description_field in COPIES:
        rows = BillOfMaterial.objects.filter(**{fk: item.pk})
        stale = rows.exclude(**{ida_field: ida, description_field: description})
        changed += stale.update(**{ida_field: ida, description_field: description,
                                   'version': F('version') + 1})
    return changed
