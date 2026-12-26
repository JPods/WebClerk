"""Reprice a document's lines when its party or price level changes (readme 106 rule 5).

Bill, 2026-11-07: "if there are lines already built into a quote at retail pricing, assigning
a customer that is wholesale price_level would update the quote to that customer's settings
and be returned from the backend." Lines were priced only when added (line_manage); this
prices them again, in the document's after_save, through the one sell-side pricing behaviour
(price_resolver.resolve_price, which also knows the customer's catalogs).

It fires when ``customer`` or ``price_level`` is in what the save changed — never at a
conversion's birth, whose lines come priced from the source. A line keeps its price when a
person fixed it (price.is_fixed, or quantity.is_fixed which locks the rates), or when a child
document already took some of it (quantity.remaining < quantity.active, or is_complete).
A locked document never gets here: the lock refuses the party change in the before hook.

The save answers with what happened, as structured detail in the hook's messages:
``{'repriced': [{line, line_number, item, old, new, resolved_by}],
'kept': [{line, line_number, why}], 'price_level': …}`` — the form says "N lines repriced to
wholesale". A price below the margin floor is flagged as every committed price is
(flag_below_margin: an Action, never a block). The entry itself does not say so: whether a
price sits below our floor is our margin, which a rep or an agent pricing a line is never
told (Q628), and the entry went out to them by the save, by <line>~reprice and by clone
(review change 5). No screen read it.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

#: The documents whose lines carry a selling price, priced by the document's customer and price
#: level. The one list: the after-save below, clone (record_clone), <line>~reprice and its
#: registration (recalc_commands) all ask it. A purchase's, a work order's, a requisition's and a
#: receipt's lines have no selling price: changing the party on one reprices nothing.
PRICED = ('quote', 'order', 'invoice')
#: Their line models, by door key.
PRICED_LINES = tuple(f'{key}_line' for key in PRICED)
#: The header fields whose change reprices the lines.
REPRICE_ON = frozenset({'customer', 'price_level'})


def reprice_lines(ctx) -> Dict[str, Any] | None:
    """The document's after_save: reprice its sell lines; the detail appended to ctx.messages."""
    obj = ctx.obj
    if ctx.model_key not in PRICED:
        return None                                   # not a sell document: its lines have no price
    if not (REPRICE_ON & set(ctx.changed)):
        return None
    if not ctx.is_update and getattr(obj, 'parent_id', None):
        return None                                   # a conversion's birth: priced by its source
    repriced: List[Dict[str, Any]] = []
    kept: List[Dict[str, Any]] = []
    for line in obj.lines.all().order_by('line_number', 'pk'):
        outcome, entry = reprice_line(line, obj)
        if outcome == 'kept':
            kept.append(entry)
        elif outcome == 'repriced':
            repriced.append(entry)
    if not repriced and not kept:
        return None
    detail = {'repriced': repriced, 'kept': kept, 'price_level': obj.price_level or ''}
    ctx.messages.append(detail)
    return detail


def reprice_line(line, doc) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    """Price one sell line again by its document's customer and price level: ('repriced', entry),
    ('kept', {line, line_number, why}), or (None, None) when nothing changes or there is no item.
    The one per-line path: the document's after_save loops over it; <line>~reprice calls it."""
    from apps.products.services.price_resolver import flag_below_margin, resolve_price
    from apps.transactions.models.base_line_model import line_item_id
    if doc._meta.model_name not in PRICED:
        raise ValueError(f'{doc._meta.model_name} lines have no selling price to resolve; only '
                         f'{", ".join(PRICED)} lines are repriced.')
    price = line.price if isinstance(line.price, dict) else {}
    qty = line.quantity if isinstance(line.quantity, dict) else {}
    why = _kept_why(price, qty)
    if why:
        return 'kept', {'line': line.pk, 'line_number': line.line_number, 'why': why}
    item_id = line.item_fk_id or line_item_id(line)   # the FK, else the item envelope's id
    if not item_id:
        return None, None                             # a note or a charge: nothing to resolve
    active = float(qty.get('active') or 0) or 1
    result = resolve_price(item_id, customer_id=doc.customer_id, qty=active, level=doc.price_level)
    old, new = float(price.get('unit') or 0), float(result.price)
    if abs(old - new) < 1e-9 and (line.price_level or '') == (doc.price_level or ''):
        return None, None
    line.price = {**price, 'unit': new}                 # unit is the input; the rest is derived
    line.price_level = doc.price_level
    line.save()
    flag_below_margin(item_id, result, doc.customer_id)
    item_env = line.item if isinstance(line.item, dict) else {}
    return 'repriced', {'line': line.pk, 'line_number': line.line_number,
                        'item': item_env.get('ida_item') or item_env.get('ida') or item_id,
                        'old': old, 'new': new, 'resolved_by': result.resolved_by}


def repriced_shows(lines: str = '') -> Dict[str, str]:
    """A repriced entry's keys as leaves of the line (or, with ``lines='lines.'``, of its
    document): what a command's registration declares for it."""
    return {'line': f'{lines}id', 'line_number': f'{lines}line_number', 'item': f'{lines}item.ida_item',
            'old': f'{lines}price.unit', 'new': f'{lines}price.unit'}


def _kept_why(price: Dict[str, Any], qty: Dict[str, Any]) -> str:
    if price.get('is_fixed') or qty.get('is_fixed'):
        return 'fixed'
    if qty.get('is_complete'):
        return 'complete'
    remaining, active = qty.get('remaining'), qty.get('active')
    if remaining is not None and active is not None and float(remaining) < float(active):
        return 'consumed'                             # a child document took some of it
    return ''
