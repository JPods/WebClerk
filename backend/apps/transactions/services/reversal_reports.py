"""Two reports that prepare negative workorders for a person to finish by hand (Bill, Q843, Q846): "I think this reversing of
workorders should be managed very much like a bundle import of data. The vast amount of hand efforts occuring outside the program."

    return_to_bom       for each selected item and its quantity, a workorder that takes the units out of stock, with a line for each
                        part of the item's bill of materials as it is now. It names no original: every line may be changed.
    reverse_workorder   for each selected workorder that was completed, a workorder that names it as its parent and takes back what
                        is not yet reversed, with the parts it consumed (workorder_bom.expand).

Each is left open: nothing moves until a person has looked it over and completes it. More than is on hand is not asked for
(Q845): the quantity is what is there, and the answer says so. One that cannot be made says why and stops no other.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Dict, List, Tuple

from django.db import transaction

from apps.core.services.door import Refused

#: In one request. Each is a document of its own.
MOST = 50


def _ids(ids) -> List[int]:
    ids = list(dict.fromkeys(int(i) for i in (ids if isinstance(ids, list) else [ids])))
    if not 0 < len(ids) <= MOST:
        raise ValueError(f'Select 1 to {MOST} records; {len(ids)} were named.')
    return ids


def quantities_for(ids: List[int], given) -> Dict[int, Decimal]:
    """The quantity of each, in the order selected: one figure for all of them, or one for each. Never assumed."""
    said = given if isinstance(given, list) else [q for q in re.split(r'[\s,;]+', str(given if given is not None else '').strip()) if q]
    try:
        figures = [Decimal(str(q)) for q in said]
        if not figures or any(isinstance(q, bool) for q in said) or not all(f.is_finite() and f > 0 for f in figures):
            raise InvalidOperation
    except InvalidOperation:
        raise ValueError('Say how many to take back, as a number above 0: one for all of them, or one for each in their order.') from None
    if len(figures) not in (1, len(ids)):
        raise ValueError(f'{len(ids)} items are selected and {len(figures)} quantities were given. Give one for all of them, or one for each.')
    return dict(zip(ids, figures * len(ids) if len(figures) == 1 else figures))


def _each(actor, model: str, ids: List[int], make: Callable[[Any], Tuple[Any, str]]) -> Dict[str, Any]:
    """``make`` for each record the person sees: {made, refused, message}. One refused leaves the others."""
    from apps.core.services.record_serialize import visible_queryset
    found = {r.pk: r for r in visible_queryset(model, actor=actor)[1].filter(pk__in=ids)}
    made, refused = [], []
    for pk in ids:
        row = {'id': pk, 'ida': getattr(found.get(pk), 'ida', '') or ''}
        try:
            if pk not in found:
                raise Refused(404, 'not_found', f'{model.capitalize()} {pk} was not found.')
            with transaction.atomic():
                workorder, said = make(found[pk])
        except Refused as e:
            refused.append({**row, 'code': e.code, 'message': f"{row['ida'] or pk}: {e.message}"})
            continue
        made.append({**row, 'workorder_id': workorder.pk, 'workorder_ida': workorder.ida, 'message': said})
    said = [f"{len(made)} workorder{'' if len(made) == 1 else 's'} made and left open" + (f', {len(refused)} not' if refused else '') + '.',
            *(r['message'] for r in made + refused)]
    return {'made': made, 'refused': refused, 'message': ' '.join(said)}


def _open(actor, data: Dict[str, Any]):
    """The workorder, through the save door as the person: their role must be one that makes workorders."""
    from apps.core.services.save import save_record
    from apps.transactions.models import WorkOrder
    return WorkOrder.objects.get(pk=save_record(actor, data, model_key='workorder').obj_id)


def _what_is_there(item, asked: Decimal) -> Tuple[Decimal, str]:
    """(the quantity to take back, what to say when it is less than asked)"""
    from apps.transactions.services.workorder_bom import OVERRIDE, _n, on_hand
    held = on_hand(item.pk)
    if not held:
        raise Refused(409, 'made_units_gone', f'asked {_n(asked)}, none on hand. {OVERRIDE}', {'asked': float(asked), 'on_hand': 0.0})
    return min(asked, held), '' if asked <= held else f' Asked {_n(asked)}, {_n(held)} on hand; {_n(asked - held)} not taken back.'


def return_to_bom(actor, ids, quantities) -> Dict[str, Any]:
    """A negative workorder for each item, its parts from today's bill of materials, one level, for a person to correct."""
    from apps.products.models import Item
    from apps.transactions.services.workorder_bom import _bom_children, _n
    ids = _ids(ids)
    asked = quantities_for(ids, quantities)

    def make(item):
        item = Item.objects.get(pk=item.pk)
        parts = _bom_children(item.pk)
        if not parts:
            raise Refused(409, 'no_bill_of_materials', 'it has no bill of materials, so there are no parts to return it to.')
        qty, said = _what_is_there(item, asked[item.pk])
        lines = [{'id': -1, 'line_type': 'build', 'item': {'item_id': item.pk}, 'quantity': {'active': float(-qty)}}]
        for n, b in enumerate(parts, 2):
            each = Decimal(str(b.quantity)) * (1 if (b.op_data or {}).get('per_batch') else qty)
            lines.append({'id': -n, 'line_type': 'consume', 'item': {'item_id': b.child_item_id},
                          'quantity': {'active': float(each)}})
        workorder = _open(actor, {'lines': lines})
        return workorder, (f'{item.ida or item.pk}: workorder {workorder.ida} takes {_n(qty)} out of stock and returns {len(parts)} '
                           f'part{"" if len(parts) == 1 else "s"} of its bill of materials.{said} Correct its lines to what came back, then complete it.')
    return _each(actor, 'item', ids, make)


def reverse_workorder(actor, ids) -> Dict[str, Any]:
    """A negative workorder for each completed build, naming it, for the units not yet reversed and the parts they used."""
    from apps.core.services.verbs import run_command
    from apps.transactions.models import WorkOrder
    from apps.transactions.services.workorder_bom import Original, _n

    def make(row):
        original = Original(WorkOrder.objects.select_for_update().get(pk=row.pk))
        if original.wo.is_count:
            raise Refused(409, 'not_a_build', 'it is a count. A count is corrected by another count (Adjust Inventory).')
        items = original.items()
        if not items:
            raise Refused(409, 'reverses_nothing', 'it has made nothing: it was never completed, or is itself a reversal.')
        waiting = WorkOrder.objects.filter(parent_model='workorder', parent_id=row.pk, is_active=True, lines__line_type='build',
                                           lines__quantity__active__lt=0, dt_journaled=0).exclude(status='complete').first()
        if waiting:
            raise Refused(409, 'reversal_open', f'workorder {waiting.ida} already takes it back and is not complete yet. Finish that one, or delete it.')
        left = {item: units for item in items if (units := original.left(item.pk)) > 0}
        if not left:
            raise Refused(409, 'more_than_made', 'all of it is already reversed.')
        lines, said = [], ''
        for n, (item, units) in enumerate(left.items(), 1):
            qty, less = _what_is_there(item, units)
            said += less
            lines.append({'id': -n, 'line_type': 'build', 'item': {'item_id': item.pk}, 'quantity': {'active': float(-qty)}})
        workorder = _open(actor, {'parent_model': 'workorder', 'parent_id': row.pk, 'lines': lines})
        for line in workorder.lines.filter(line_type='build').order_by('line_number', 'id'):
            run_command(actor, 'expand', 'workorder', workorder.pk, {'line_id': line.pk, 'depth': 1})
        units = ', '.join(f"{_n(-Decimal(str(line['quantity']['active'])))} {item.ida or item.pk}" for item, line in zip(left, lines))
        return workorder, f'{row.ida or row.pk}: workorder {workorder.ida} takes back {units}.{said} Check its lines, then complete it.'
    return _each(actor, 'workorder', _ids(ids), make)
