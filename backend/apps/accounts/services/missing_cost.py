"""What an invoice is about to post without: a cost its lines hold and no stock answers for (Bill, 2027-01-01, Q931: "warn").

An invoice's cost of goods comes from its lines' stock movements and shortages (journalize.cost_parts). A line saved
before sales wrote movements (2026-09-26) has neither, so its revenue posts and its cost does not. Seven invoices of
wc_demo posted so, and nothing said it. An older one that does hold its cost loses it when it is unjournalized and
journalized again. Nothing here posts, changes an entry or stops one: journalize_invoice finds it, before it posts,
and every door says it (journal_preview and the Journalize report before; the journalize command's answer after).

Not warned of, for zero is right: an item that holds no stock (a service, people's time), a line with no item, a line
with a movement, at whatever cost, and a line with a shortage, open or filled by a receipt not posted yet.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, Optional

from django.apps import apps as dj_apps

from apps.accounts.services.posted_cost import CENT, _cost_accounts, _dec, _net

#: How many lines a warning names before it counts the rest.
NAMED = 5


def _held_before(invoice, lines) -> Decimal:
    """What the ledger held as this invoice's cost until it was last unjournalized; 0 when it never was, or held none.
    An unjournalize writes its reversals after every row the invoice posted, so they are the ones above the last."""
    rows = dj_apps.get_model('accounts', 'GlJournal').objects.filter(source_id=invoice.pk)
    last = rows.filter(source_model='invoice').order_by('-pk').values_list('pk', flat=True).first()
    if not last:
        return Decimal('0')
    return -_net(rows.filter(source_model='invoice_reversal', pk__gt=last,
                             account__in=_cost_accounts(lines))).quantize(CENT)


def _without_stock(lines) -> tuple:
    """([(line, tracked)], whether any line has stock behind it) of the lines that name an item and have no movement and no shortage. ``tracked`` is False for
    an item that holds no stock. An item no longer in the database counts as tracked: nothing says it was not."""
    from apps.core.models.pending import DEFICIT_PURPOSE, Pending
    from apps.transactions.models.base_line_model import line_item_id
    from apps.transactions.services.time_billing import is_time
    ids = [line.pk for line in lines]
    behind = set(dj_apps.get_model('products', 'InventoryMovement').objects.filter(
        parent_model='invoiceline', parent_id__in=ids).values_list('parent_id', flat=True))
    behind |= {int(pk) for pk in Pending.objects.filter(
        purpose=DEFICIT_PURPOSE, changes__parent_model='invoiceline',
        changes__parent_id__in=ids).values_list('changes__parent_id', flat=True)}
    left = [(line, line_item_id(line)) for line in lines if line.pk not in behind and not is_time(line.item_fk)]
    items = dj_apps.get_model('products', 'Item').objects.only('id', 'flags').in_bulk([item for _l, item in left if item])
    return [(line, item not in items or not items[item].is_not_tracked) for line, item in left if item], bool(behind)


def missing_cost(invoice, lines) -> Optional[Dict[str, Any]]:
    """{ida, lines: [name], cost, held_before} of what this invoice would post without, or None. Read before it posts."""
    left, some_stock = _without_stock(lines)
    if not left:
        return None
    cost = {line.pk: _dec((line.totals or {}).get('cost')) for line in lines}
    held = _held_before(invoice, lines)
    # An entry from before layers was made from the lines' own cost: then an item that holds no stock had a part in it.
    from_lines = bool(held) and held == sum(cost.values()).quantize(CENT)
    # And what it held is lost even where a line's cost was set to 0 since: no line has stock to take it from.
    lost = bool(held) and not some_stock
    missing = [line for line, tracked in left if (cost[line.pk] and (tracked or from_lines))
               or (lost and tracked and _dec((line.quantity or {}).get('active')))]
    if not missing:
        return None
    return {'ida': invoice.ida or str(invoice.pk), 'lines': [_named(line) for line in missing],
            'cost': sum(cost[line.pk] for line in missing).quantize(CENT), 'held_before': held}


def _named(line) -> str:
    item = line.item if isinstance(line.item, dict) else {}
    known = getattr(line.item_fk, 'ida', '') or item.get('ida_item') or item.get('description')
    return f'line {line.line_number or line.pk}' + (f' ({known})' if known else '')


def sees_cost(actor) -> bool:
    """May this person read an invoice's cost? Our own code may; nobody known may not."""
    from apps.core.services.role_filter import get_allowed_fields
    if actor is None:
        return False
    return not actor.is_guarded or {'totals.cost', 'lines.totals.cost'} <= set(get_allowed_fields(actor, 'invoice'))


def warning(found: Optional[Dict[str, Any]], *, figures: bool) -> str:
    """The warning in words, the same before posting and after; '' when there is none. Without ``figures``, no amount."""
    if not found:
        return ''
    names, more = found['lines'][:NAMED], len(found['lines']) - NAMED
    said = (f"{found['ida']} posts no cost for {', '.join(names)}{f' and {more} more' if more > 0 else ''}: no stock movement "
            f"or shortage stands behind {'it' if len(found['lines']) == 1 else 'them'}.")
    if figures and found['cost']:
        said += f" Missing cost: {found['cost']:,.2f}."
    if found['held_before']:
        said += (f" Before it was unjournalized, the ledger held {found['held_before']:,.2f} of its cost." if figures
                 else ' Before it was unjournalized, the ledger held its cost.')
    return said
