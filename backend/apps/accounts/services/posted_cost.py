"""What a journalized invoice's goods cost in the ledger, for its margin (Bill, 2027-01-01, Q918: "yes").

An invoice's ``totals.cost`` is its lines' cost when it was saved: the item's last cost, as a rule. Journalizing
posts what the goods' layers cost, which may be another figure: 1073-inv showed cost 18.00 and a loss, and its
cost of goods sold was 9.54. Once it is journalized its margin is worked from the ledger. Served on a GET
(payload['posted_cost']), never stored; an invoice that is not journalized, or was unjournalized, has none and
shows its lines' cost as before.

The cost is the ledger's rows, never worked out again from the stock:
- the standing rows of the invoice's own entry on its cost accounts (a credit memo's are negative);
- for goods it shipped before they were received, what the receipt that brought them posted to cost for them.
  ``complete`` is False while such a receipt is not journalized: part of the cost is not in the ledger yet.

The rows name no line. What each line took (journalize.cost_parts, which the entry was made from) says how the
entry divides, and is served only when it adds up to the entry. An entry made before layers followed sales was
made from the lines' own cost, and divides by that; one that matches neither has no cost by line.

Where the lines hold a cost and the ledger holds none for it, the cost is not known, and is served as None with its
margin: an item that holds no stock, a shortage filled by a receipt not journalized yet, or a sale saved before
stock movements were kept (2026-09-26). Zero is served where it is so: the lines cost nothing, the goods came
from stock that cost nothing, or a sale and its return cancel.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, Optional

from django.apps import apps as dj_apps

CENT = Decimal('0.01')
#: Who posts the cost of goods that came in after they were shipped (journalize._shortage_filled).
FILLED_BY = ('receipt', 'receipt_reversal', 'workorder', 'workorder_reversal')


def _dec(value) -> Decimal:
    return Decimal(str(value or 0))


def _net(rows) -> Decimal:
    return sum((_dec(r.debit) - _dec(r.credit) for r in rows), Decimal('0'))


def _cost_accounts(lines) -> set:
    """Where an invoice's cost posts: the chart's cost of sales accounts, and any other its items name."""
    from apps.accounts.services.chart import mapped_account
    from apps.accounts.services.journalize import _get_item_gls
    accounts = set(dj_apps.get_model('accounts', 'GlAccount').objects.filter(type='cost-of-sales').values_list('ida', flat=True))
    accounts |= {_get_item_gls(pk).get('cogs') for pk in {l.item_fk_id for l in lines if l.item_fk_id}}
    return (accounts | {mapped_account('cost_of_goods_sold')}) - {None, ''}


def _by_line(lines, entry: Decimal) -> Optional[Dict[int, Decimal]]:
    """{line id: its part of the invoice's own entry}, to the cent; None when nothing on record adds up to it."""
    from apps.accounts.services.journalize import cost_parts
    from apps.transactions.services.time_billing import is_time
    out = {line.pk: Decimal('0') for line in lines}
    items: dict = {}                              # {item id: {line id: cost}}, as the entry rounds: once an item
    for line_id, item_id, cost in cost_parts(lines, posted=True)[1]:
        held = items.setdefault(item_id, {})
        held[line_id] = held.get(line_id, Decimal('0')) + cost
    for held in items.values():
        left = sum(held.values()).quantize(CENT)
        for n, (line_id, cost) in enumerate(held.items(), 1):
            part = left if n == len(held) else cost.quantize(CENT)
            out[line_id] += part
            left -= part
    own = {line.pk: _dec((line.totals or {}).get('cost')).quantize(CENT) for line in lines}
    for line in lines:
        if is_time(line.item_fk):                 # our people's time: the line's own cost (time_billing.labor_cost)
            out[line.pk] += own[line.pk]
    return next((cost for cost in (out, own) if sum(cost.values()) == entry), None)


def _filled_later(lines, accounts) -> tuple:
    """({line id: cost}, complete): what receipts posted to cost for goods these lines shipped short."""
    from apps.accounts.services.journalize import _shortage_filled
    from apps.core.models.pending import DEFICIT_PURPOSE
    from apps.products.services.inventory.inventory_layers import fills_of
    line_of = {pk: int(parent) for pk, parent in dj_apps.get_model('core', 'Pending').objects.filter(
        purpose=DEFICIT_PURPOSE, changes__parent_model='invoiceline',
        changes__parent_id__in=[l.pk for l in lines]).values_list('pk', 'changes__parent_id')}
    fills = {str(move.pk): (line_of[fill['deficit_id']], move) for fill, move in fills_of(line_of)} if line_of else {}
    cost: Dict[int, Decimal] = {}
    for row in dj_apps.get_model('accounts', 'GlJournal').objects.filter(
            event_id__in=list(fills), source_model__in=FILLED_BY, account__in=accounts):
        line_id = fills[row.event_id][0]
        cost[line_id] = cost.get(line_id, Decimal('0')) + _net([row])
    waits = any(not move.dt_journaled and _shortage_filled(move, 'posted cost')[1] for _line, move in fills.values())
    return cost, not waits


def _unknown(lines, rows, complete: bool) -> bool:
    """True when a line holds a cost and nothing in the ledger, or in the stock it was posted from, answers for it.
    ``rows``: the invoice's own rows on its cost accounts."""
    from apps.accounts.services.journalize import cost_parts
    undone = set(rows.exclude(reversal_of=None).values_list('reversal_of', flat=True))
    if rows.filter(reversal_of=None).exclude(pk__in=undone).exists():
        return False
    costed = {line.pk for line in lines if _dec((line.totals or {}).get('cost'))}
    return bool(costed) and (not complete or bool(costed - {line_id for line_id, _item, _cost in cost_parts(lines, posted=True)[1]}))


def _margin(amount: Decimal, cost: Decimal) -> Dict[str, float]:
    return {'cost': float(cost), 'margin': float(amount - cost)}


def posted_cost(invoice) -> Optional[Dict[str, Any]]:
    """{cost, margin, margin_pc, complete, lines: {line id: {cost, margin}} or None}; None when the ledger holds no
    standing entry of this invoice. cost, margin and margin_pc are None when the ledger holds no cost for lines
    that have one (_unknown)."""
    from apps.accounts.services.journalize import _posted_and_not_reversed
    GlJournal = dj_apps.get_model('accounts', 'GlJournal')
    if not invoice.dt_journaled or not _posted_and_not_reversed(GlJournal, invoice.pk, 'invoice'):
        return None
    lines = list(invoice.lines.select_related('item_fk').order_by('pk'))
    accounts = _cost_accounts(lines)
    rows = GlJournal.objects.filter(source_id=invoice.pk, source_model__in=('invoice', 'invoice_reversal'),
                                    account__in=accounts)
    entry = _net(rows).quantize(CENT)
    later, complete = _filled_later(lines, accounts)
    if not later and _unknown(lines, rows, complete):
        return {'cost': None, 'margin': None, 'margin_pc': None, 'complete': complete, 'lines': None}
    cost = entry + sum(later.values(), Decimal('0'))
    amount = _dec((invoice.totals or {}).get('amount'))
    divided = _by_line(lines, entry)
    return {
        **_margin(amount, cost), 'complete': complete,
        'margin_pc': float(((amount - cost) / amount * 100).quantize(CENT)) if amount > 0 else 0.0,   # as the totals engine
        'lines': None if divided is None else {
            str(line.pk): _margin(_dec((line.totals or {}).get('amount')), divided[line.pk] + later.get(line.pk, Decimal('0')))
            for line in lines},
    }


def posted_cost_for(actor, invoice) -> Dict[str, Any]:
    """{'posted_cost': posted_cost} for a reader whose role views cost and margin on an invoice, on its lines too
    for those. {} for anyone else: a customer's answer does not name the figure either."""
    from apps.core.services.role_filter import get_allowed_fields
    views = set(get_allowed_fields(actor, 'invoice'))
    if not {'totals.cost', 'totals.margin'} <= views:
        return {}
    out = posted_cost(invoice)
    if out and not {'lines.totals.cost', 'lines.totals.margin'} <= views:
        out['lines'] = None
    return {'posted_cost': out}
