"""The Inventory adjustment list: the items chosen, with what each has now and blank columns for what it should have, as a
spreadsheet file (Report RPT-ITEM-ADJUSTMENT-LIST; Bill, Q847: "exporting the list of items with or without BOM to be
adjusted in a spreadsheet"). It comes back as a bundle record: apps/products/readmes/inventory_adjustment.md.
"""
from __future__ import annotations

import csv
import io
from datetime import date
from typing import Any, Dict, List

from apps.core.services.door import Refused

COLUMNS = ('uuid', 'ida', 'name', 'part_of', 'on_hand', 'cost', 'new_quantity', 'new_cost', 'reason', 'account')
#: How many items one file is made of at most.
MOST = 5000


def _text(value) -> str:
    """A name that begins like a formula is text to the spreadsheet, not something it runs."""
    text = str(value or '')
    return f"'{text}" if text[:1] in ('=', '+', '-', '@', '\t', '\r') else text


def adjustment_list(actor, ids: List[int], with_bom: bool = False) -> Dict[str, Any]:
    """{content, filename, items, parts}. Each item is one row, whether chosen or a part of one: an adjustment holds an
    item on one line. ``with_bom`` lists the parts of each item's BOM, one level, beneath it. Items that hold no stock
    (not tracked) are left out."""
    from apps.core.services.record_serialize import visible_queryset
    from apps.products.services.bom_ops import list_bom_lines
    from apps.transactions.services.inventory_adjustment import standing
    try:
        wanted = [int(i) for i in (ids if isinstance(ids, (list, tuple)) else [ids])]
    except (TypeError, ValueError):
        raise Refused(400, 'items_required', 'Say which items: ids is a list of item ids.')
    if not wanted:
        raise Refused(400, 'items_required', 'Select the items to list first.')
    if len(wanted) > MOST:
        raise Refused(400, 'too_many_items', f'One file lists {MOST} items at most; select fewer.')
    seen = visible_queryset('item', actor=actor)[1]
    chosen = {i.pk: i for i in seen.filter(pk__in=wanted)}
    rows, listed = [], set()

    def add(item, part_of=''):
        if item.pk in listed or item.is_not_tracked:
            return 0
        listed.add(item.pk)
        has = standing(item.pk)
        rows.append([str(item.uuid), _text(item.ida), _text(item.name), _text(part_of), float(has['on_hand']), float(has['cost']),
                     '', '', '', ''])
        return 1

    items = parts = 0
    for pk in dict.fromkeys(wanted):
        item = chosen.get(pk)
        if item is None:
            continue
        items += add(item)
        if with_bom:
            children = [b.child_item_id for b in list_bom_lines(pk, as_of=date.today()) if getattr(b, 'is_active', True)]
            held = {c.pk: c for c in seen.filter(pk__in=children)}
            for child in children:                       # one chosen itself is listed in its own place
                if child in held and child not in chosen:
                    parts += add(held[child], item.ida or item.name)
    out = io.StringIO()
    writer = csv.writer(out, lineterminator='\n')
    writer.writerow(COLUMNS)
    writer.writerows(rows)
    return {'content': out.getvalue(), 'filename': f'inventory-adjustment-{date.today():%Y-%m-%d}.csv', 'items': items, 'parts': parts}
