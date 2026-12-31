"""The inventory adjustment: items, quantities and costs put right on one document, with the reason, the account
each difference goes to, and the dollars shown before anything moves (Bill, Q847, 2026-12-29: "a similar window in wc3
where items, quantities, and costs are listed. User can make changes, explain reasons, and see $ by account code
changes").

It is a count workorder whose lines are ``restate`` lines. A line says what the item should be, in ``adjustment``:

    on_hand, cost      what the item has now: the server's, at every save and again under lock at Complete
    new_quantity       what it should have; or ``change``, the difference (one of them, not both)
    new_cost           what one of them should cost
    reason, account    why, and the account the difference goes to; the workorder's config.adjustment gives both
                       for lines that name none, and shrinkage (or opening equity) is the account when neither does

Blank is not zero: a value not given leaves the item as it is. Saving moves nothing. ``workorder~complete`` moves the
stock, through Pendings; ``workorder~adjustment_preview`` runs the same function and rolls it back, so what is shown is
what would be posted, by the poster that posts it (accounts/services/journalize.journalize_workorder).

What the layers do, under every costing method. Less stock leaves by the item's costing method, at the cost of the layers
it leaves. More stock is a new layer. A new cost never edits a layer, whose cost entries already posted were valued at:
what is left in each layer goes out at its cost and comes in, in the same order, in a layer at the new one.

A mistake is corrected by another adjustment. ~/code/WebClerk/app/working/audit/fixes/inventory-adjustment-design.md
"""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

from apps.core.services.door import Refused

RESTATE = 'restate'
NUMBERS = ('new_quantity', 'change', 'new_cost')
WORDS = ('reason', 'account')
SERVERS = ('on_hand', 'cost')
#: Accounts whose balance is kept by records of their own: an adjustment posted there would part them.
KEPT_BY_RECORDS = {'inventory': 'the stock', 'receivables': 'invoices and cash', 'payables': 'receipts and cash',
                   'cash': 'cash records', 'tax': 'invoices'}
PLACES = Decimal('0.0001')
CENTS = Decimal('0.01')


def _d(value) -> Decimal:
    return Decimal(str(value or 0))


def _name(line) -> str:
    item = line.item if isinstance(line.item, dict) else {}
    what = item.get('ida_item') or item.get('ida') or item.get('description') or f'item {_item_id(line)}'
    return f'Line {line.line_number or line.pk or "(new)"} ({what})'


def _item_id(line) -> Optional[int]:
    from apps.transactions.models.base_line_model import line_item_id
    return line_item_id(line)


def gave_new_cost(receipt_line) -> str:
    """Why a receipt line's cost and its receiving now stand, or ''. Bill, Q862 (2026-12-29): after an inventory adjustment has given
    stock a new cost, its receipt may not be re-costed or canceled. The adjustment moved the goods to a layer of its own at the new
    cost (complete: takes_over), which carries the receipt line as its parent; the line still names the layer it made, now empty.
    Canceling the receipt (ended.py) and changing its cost (line_door.reconcile_receipt_layers) both ask here."""
    from apps.products.models.inventory_layer import InventoryLayer, InventoryMovement
    from apps.transactions.models import WorkOrderLine
    if not receipt_line.pk or not receipt_line.inventory_layer_id:
        return ''
    took_over = list(InventoryLayer.objects.filter(parent_model='receiptline', parent_id=receipt_line.pk)
                     .exclude(pk=receipt_line.inventory_layer_id).order_by('-pk').values_list('pk', flat=True))
    if not took_over:
        return ''
    line_id = (InventoryMovement.objects.filter(inventory_layer_id__in=took_over, parent_model='workorderline')
               .order_by('-pk').values_list('parent_id', flat=True).first())
    line = WorkOrderLine.objects.select_related('workorder').filter(pk=line_id).first() if line_id else None
    named = f'inventory adjustment {line.workorder.ida or line.workorder.pk}' if line else 'an inventory adjustment'
    return (f'the stock it received was given a new cost by {named}, so the receipt no longer holds it at its own cost. Correct the '
            f'stock or its cost with another inventory adjustment.')


def _is_restate(line) -> bool:
    return getattr(line, 'line_type', None) == RESTATE


# ── The line as it is saved ─────────────────────────────────────────────────────────────────

def _read(line) -> Dict[str, Any]:
    """The line's own words, checked: numbers are numbers or None, blank is None."""
    sent = line.adjustment if isinstance(line.adjustment, dict) else {}
    unknown = sorted(set(sent) - {*NUMBERS, *WORDS, *SERVERS})
    if unknown:
        raise Refused(400, 'adjustment_unknown', f'{_name(line)}: adjustment holds {", ".join((*NUMBERS, *WORDS))}, not '
                      f'{", ".join(map(str, unknown))}.', {'unknown': unknown})
    out: Dict[str, Any] = {}
    for key in NUMBERS:
        value = sent.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            out[key] = None
            continue
        try:
            number = None if isinstance(value, bool) else Decimal(str(value).strip())
        except InvalidOperation:
            number = None
        if number is None or not number.is_finite():
            raise Refused(400, 'adjustment_number', f'{_name(line)}: {key} is a number, or blank to leave it as it is.',
                          {'field': key})
        out[key] = float(round(number, 6))
    if out['new_quantity'] is not None and out['change'] is not None:
        raise Refused(400, 'adjustment_twice', f'{_name(line)}: give the new quantity or the change, not both.',
                      {'fields': ['new_quantity', 'change']})
    for key in ('new_quantity', 'new_cost'):
        if (out[key] or 0) < 0:
            raise Refused(400, 'adjustment_below_zero', f'{_name(line)}: {key} is what is on the shelf, so it is 0 or more.',
                          {'field': key})
    for key in WORDS:
        out[key] = str(sent.get(key) or '').strip()
    return out


def standing(item_id: int) -> Dict[str, Any]:
    """What the item has now: on hand, its layers with stock left, and what one is worth (the layers' average, or the
    item's own average when no layer holds any)."""
    from apps.products.models import Item
    from apps.products.models.inventory_layer import InventoryLayer
    from apps.products.services.price_resolver import resolve_cost
    item = Item.objects.get(pk=item_id)
    layers = [layer for layer in InventoryLayer.objects.filter(item_id=item_id).order_by('id') if _d(layer.remaining_qty()) > 0]
    held = sum((_d(layer.remaining_qty()) for layer in layers), Decimal('0'))
    value = sum((_d(layer.remaining_qty()) * _landed(layer) for layer in layers), Decimal('0'))
    if held:
        cost = (value / held).quantize(PLACES)
    else:
        worth = resolve_cost(item_id, basis='avg')
        cost = _d(worth.unit).quantize(PLACES) if worth.basis == 'avg' else Decimal('0')
    return {'item': item, 'on_hand': _d((item.quantity or {}).get('on_hand')), 'layers': layers, 'value': value, 'cost': cost}


def _landed(layer) -> Decimal:
    """What the journal values this layer at."""
    return _d((layer.cost or {}).get('landed'))


def settle(line) -> None:
    """Before a restate line is saved: its words are read, its account is one that may be used, and the server fills what
    the item has now. One that has moved stock does not change."""
    if line.pk and any(isinstance(e, dict) and e.get('kind') == RESTATE for e in (line.events or [])):
        was = type(line).objects.filter(pk=line.pk).values('adjustment', 'line_type', 'item_fk_id').first() or {}
        if any(was.get(key) != getattr(line, key) for key in was):
            raise Refused(409, 'adjustment_complete', f'{_name(line)} is done and is the record of it. Make another adjustment '
                          'to change the item again.', {'line_id': line.pk})
        return
    if not _is_restate(line):
        if line.adjustment:
            raise Refused(400, 'adjustment_on_restate', f'{_name(line)}: only a restate line, on a workorder of kind count, holds an '
                          'adjustment.', {'line_id': line.pk})
        return
    header = line.parent
    if header is None or getattr(header, 'kind', '') != 'count':
        raise Refused(400, 'restate_on_count', 'A restate line belongs on a workorder of kind count.', {'line_id': line.pk})
    words = _read(line)
    item_id = _item_id(line)
    if words['account']:
        usable_account(words['account'], item_id, _name(line))
    line.adjustment = {**words, **_now(item_id)}


def _now(item_id: Optional[int]) -> Dict[str, Any]:
    from apps.products.models import Item
    if not item_id or not Item.objects.filter(pk=item_id).exists():
        return {'on_hand': 0.0, 'cost': 0.0}
    has = standing(item_id)
    return {'on_hand': float(has['on_hand']), 'cost': float(has['cost'])}


def refuse_line(line, *, deleted: bool) -> None:
    """What the line door refuses of a restate line (line_door._refuse_correction)."""
    from apps.transactions.services.line_door import _is_tracked
    header = line.parent
    if deleted:
        if any(isinstance(e, dict) for e in (line.events or [])):
            raise Refused(409, 'adjustment_complete', f'{_name(line)} is done and is the record of it; it cannot be deleted. '
                          'Make another adjustment to change the item again.', {'line_id': line.pk})
        return
    if not _is_tracked(_item_id(line)):
        raise Refused(400, 'item_not_tracked', f'{_name(line)}: this item holds no stock (not tracked), so there is nothing to '
                      'adjust.', {'line_id': line.pk})
    if getattr(header, 'status', '') == 'complete' and not line.events:
        raise Refused(409, 'adjustment_complete', 'This adjustment is complete. Make another one for more changes.',
                      {'line_id': line.pk})


def refuse_mixed(line) -> None:
    """A count or adjust line moves its stock as it is saved and a restate line at Complete: a workorder holds one or the other."""
    others = type(line).objects.filter(workorder_id=line.workorder_id).exclude(pk=line.pk)
    if (others.exclude(line_type=RESTATE) if _is_restate(line) else others.filter(line_type=RESTATE)).exists():
        raise Refused(400, 'lines_mixed', 'A workorder holds restate lines, which move at Complete, or count and adjust lines, '
                      'which move as they are saved, not both. Put these on a workorder of their own.', {'line_id': line.pk})


# ── The account ─────────────────────────────────────────────────────────────────────────────

def usable_account(code: str, item_id: Optional[int], who: str) -> None:
    """Refuse an account that is not an active one of the chart, or whose balance is kept by records of its own."""
    from apps.accounts.services.chart import UndefinedAccountError, require_account
    from apps.accounts.services.journalize import _get_item_gls
    try:
        account = require_account(code, used_by=who)
    except UndefinedAccountError as e:
        raise Refused(400, 'account_unknown', '; '.join(e.messages), {'account': code})
    kept = KEPT_BY_RECORDS.get(account.used_for or '')
    if not kept and item_id and code == (_get_item_gls(item_id) or {}).get('inventory'):
        kept = KEPT_BY_RECORDS['inventory']
    if kept:
        raise Refused(400, 'account_not_for_adjustment', f'{who}: {code} is kept by {kept}, so an adjustment is not posted '
                      'against it. Choose the account that takes the difference, such as shrinkage, scrap or a variance.',
                      {'account': code})


def _defaults(wo) -> Dict[str, str]:
    from apps.accounts.services.chart import role_account
    config = wo.config if isinstance(wo.config, dict) else {}
    given = config.get('adjustment') if isinstance(config.get('adjustment'), dict) else {}
    used_by = f'workorder {wo.ida or wo.pk}'
    return {'reason': str(given.get('reason') or '').strip(),
            'account': str(given.get('account') or '').strip()
            or role_account('opening_balance_equity' if config.get('opening') else 'scrap', used_by=used_by)}


# ── The work: one function, for the preview and for Complete ────────────────────────────────

def _lines(wo) -> List[Any]:
    from apps.transactions.models import WorkOrderLine
    return list(WorkOrderLine.objects.filter(workorder_id=wo.pk).order_by('line_number', 'id'))


def _refuse_state(wo, lines) -> None:
    from apps.transactions.services import journal_blocks
    from apps.transactions.services.validate_status import COMPLETING, NEGATING, word
    if getattr(wo, 'kind', '') != 'count' or not any(_is_restate(l) for l in lines):
        raise Refused(400, 'count_workorder', 'This workorder has no line that waits for Complete. Count and adjust lines moved '
                      'their stock when they were saved; an adjustment is a count workorder with restate lines.', wo.pk)
    if wo.status == 'complete' or wo.dt_journaled or any(l.events for l in lines):
        raise Refused(409, 'workorder_complete', 'This adjustment is complete. Make another one to change the items again.', wo.pk)
    if word(wo.status) in NEGATING | COMPLETING:
        raise Refused(409, 'workorder_ended', f'This workorder is {wo.status}. Set it back to planned first.', wo.pk)
    held = journal_blocks.blocked_by(wo, 'workorder')
    if held:
        raise Refused(409, 'journal_held', journal_blocks.coaching(wo, 'workorder'), {'status': held})
    seen: Dict[int, Any] = {}
    for line in lines:
        first = seen.setdefault(_item_id(line), line)
        if first is not line:
            raise Refused(409, 'item_twice', f'{_name(first)} and {_name(line)} are the same item. Keep one of them: a line says '
                          'what the item should be.', {'line_ids': [first.pk, line.pk]})


def _adjust(line, defaults, actor) -> Dict[str, Any]:
    """Move one line's stock and answer what it did, and what is still missing from it."""
    from apps.transactions.services.line_door import _stock_warehouse
    from apps.transactions.services.workorder_bom import _apply
    item_id, words = _item_id(line), _read(line)
    reason, account = words['reason'] or defaults['reason'], words['account'] or defaults['account']
    usable_account(account, item_id, _name(line))
    has = standing(item_id)
    now, cost = has['on_hand'], has['cost']
    target = (_d(words['new_quantity']) if words['new_quantity'] is not None else now + _d(words['change']))
    new_cost = None if words['new_cost'] is None else _d(words['new_cost']).quantize(PLACES)
    change = target - now
    if target < 0 and change:
        raise Refused(409, 'stock_below_zero', f'{_name(line)}: a change of {float(change):+g} on {float(now):g} on hand leaves '
                      f'{float(target):g}. An adjustment says what is on the shelf, which is 0 or more.', {'line_id': line.pk})
    missing: List[str] = []
    if not reason:
        missing.append(f'{_name(line)}: say why, on the line or for the whole adjustment.')
    if change > 0 and not cost and new_cost is None:
        missing.append(f'{_name(line)}: the item has no cost now, so say the new cost of what comes in (0 if it is worth nothing).')

    line._actor = actor
    line.adjustment = {**words, 'on_hand': float(now), 'cost': float(cost), 'reason': reason, 'account': account}
    line.save(update_fields=['adjustment', 'dt_modified', 'version'])
    record = {'reason': reason, 'account': account, 'on_hand': float(now), 'cost': float(cost)}
    said = f'adjustment: {reason}'
    deltas, layer = {}, None
    if change:
        deltas = {'on_hand': float(change)}
        layer = ([{'consume': float(-change), 'warehouse_id': None}] if change < 0 else
                 [{'found': float(change), 'warehouse_id': _stock_warehouse(line), 'fill_short': now < 0,
                   'unit_cost': float(cost if new_cost is None else new_cost)}])
    # Nothing to change is recorded too: somebody looked, and the figures were right.
    moved = _apply(line, item_id, deltas, reason=said, layer=layer, event_extra=record)
    if float((moved.changes.get('consumed') or {}).get('short') or 0):
        raise Refused(409, 'layers_short', f'{_name(line)}: the item\'s layers hold less than its on hand says, so its value cannot '
                      'be worked out. Run the balance check on the item first.', {'line_id': line.pk, 'item_id': item_id})
    if new_cost is not None:
        specs = []
        for held in standing(item_id)['layers']:
            if _landed(held) != new_cost:
                left = float(_d(held.remaining_qty()))
                specs += [{'consume': left, 'layer_id': held.pk},
                          {'found': left, 'warehouse_id': held.warehouse_id, 'unit_cost': float(new_cost), 'takes_over': held.pk}]
        if specs:
            _apply(line, item_id, {}, reason=said, layer=specs, event_extra={**record, 'new_cost': float(new_cost)})
        # A cost set by hand leaves its comment on the item and its entry in the Log (Q908, Q909).
        from apps.core.services import cost_by_hand
        cost_by_hand.adjusted(actor, has['item'], line, reason)
    after = standing(item_id)
    return {'line_id': line.pk, 'line_number': line.line_number, 'ida_item': has['item'].ida or '',
            'on_hand': float(now), 'cost': float(cost), 'new_quantity': float(after['on_hand']), 'new_cost': float(after['cost']),
            'change': float(change), 'value_change': float((after['value'] - has['value']).quantize(CENTS)),
            'account': account, 'reason': reason, 'missing': missing, 'recosts': new_cost is not None}


def _run(wo_id: int, actor) -> Dict[str, Any]:
    """Do the whole adjustment, up to its entry, and answer it. The preview rolls this back; Complete keeps it."""
    from apps.products.models import Item
    from apps.transactions.models import WorkOrder
    from apps.transactions.services.journal_preview import preview_for
    from apps.core.services.verbs import open_to
    wo = WorkOrder.objects.select_for_update().get(pk=wo_id)
    lines = _lines(wo)
    _refuse_state(wo, lines)
    # Held until the end, in one order, so nothing sells between the reading and the move.
    list(Item.objects.select_for_update().filter(pk__in=[_item_id(l) for l in lines]).order_by('pk').values_list('pk'))
    defaults = _defaults(wo)
    done = [_adjust(line, defaults, actor) for line in lines]
    wo.status = 'complete'
    wo.save(update_fields=['status', 'dt_modified', 'version'])

    entry = preview_for('workorder', wo.pk)
    accounts: Dict[str, Dict[str, Any]] = {}
    for row in entry['entries']:
        held = accounts.setdefault(row['account'], {'account': row['account'], 'name': row['name'], 'debit': Decimal('0'), 'credit': Decimal('0')})
        held['debit'] += _d(row['debit'])
        held['credit'] += _d(row['credit'])
    by_account = [{**a, 'debit': float(a['debit']), 'credit': float(a['credit'])} for _, a in sorted(accounts.items())]
    missing = [text for d in done for text in d.pop('missing')]
    recosts = any([d.pop('recosts') for d in done])
    if recosts and not open_to(actor, 'journalize', 'workorder'):
        missing.append('A line changes a cost, so accounting or an admin completes this adjustment.')
    # A pair of rows whose value is nothing is not an entry; anything else that kept the poster from an entry is a fault to say.
    if not entry['entries'] and entry['note'] != _no_entries():
        missing.append(f'The entry cannot be posted: {entry["note"]}')
    rows = [[e['account'], e['debit'], e['credit'], e['note']] for e in entry['entries']]
    stamp = hashlib.sha256(json.dumps([done, rows], sort_keys=True).encode()).hexdigest()
    return {'lines': done, 'accounts': by_account, 'debits': entry['debits'], 'credits': entry['credits'],
            'balanced': entry['balanced'], 'missing': missing, 'recosts': recosts, 'stamp': stamp}


def _no_entries() -> str:
    from apps.accounts.services.journalize import COMPLETES_NO_ENTRIES
    return COMPLETES_NO_ENTRIES


def adjustment_preview(ctx) -> Dict[str, Any]:
    """POST /wcapi/workorder/<id>/adjustment_preview/ — what Complete would move and post, for the lines as they stand
    saved. It is Complete itself, rolled back."""
    from apps.core.services.unit_of_work import undone
    from apps.core.services.verbs import open_to
    with undone():                                  # a preview writes nothing
        answer = _run(ctx.obj.pk, ctx.actor)
    answer.pop('recosts')
    return {**answer, 'may_post': open_to(ctx.actor, 'journalize', 'workorder')}


def complete(ctx) -> Dict[str, Any]:
    """POST /wcapi/workorder/<id>/complete/ {stamp} on an adjustment: the stock moves and the entry the preview showed is
    posted, or nothing is done. ``stamp`` is the preview's: a different result means the stock changed since."""
    from apps.core.services.verbs import open_to
    from apps.transactions.services import journal_commands
    wo = ctx.obj
    _refuse_state(wo, _lines(wo))
    shown = str((ctx.data or {}).get('stamp') or '')
    if not shown:
        raise Refused(409, 'preview_first', 'See what this adjustment does first (Preview), then complete it: Complete posts what '
                      'the preview showed.', wo.pk)
    may_post = open_to(ctx.actor, 'journalize', 'workorder')
    done = _run(wo.pk, ctx.actor)                   # any refusal below undoes it: run_command is one transaction
    if done['recosts'] and not may_post:
        raise Refused(403, 'cost_is_accountings', 'This adjustment changes a cost, so accounting or an admin completes it. A change '
                      'of quantity alone you may complete yourself.', wo.pk)
    if done['missing']:
        raise Refused(409, 'adjustment_incomplete', ' '.join(done['missing']), {'missing': done['missing']})
    if done['stamp'] != shown:
        raise Refused(409, 'changed_since_preview', 'Nothing was done: the stock, a cost or a line changed since the preview. '
                      'Preview again and complete what it shows.', wo.pk)
    wo.refresh_from_db()
    reasons = '; '.join(dict.fromkeys(line['reason'] for line in done['lines']))
    note = f'Adjustment complete, {len(done["lines"])} line(s): {reasons}'
    if may_post:
        journal_commands.journalize(ctx)
    else:
        note += '. Its entry waits for accounting to journalize it'
    return {'workorder_id': wo.pk, 'lines_applied': len(done['lines']), 'process_note': note,
            'adjustment': {'accounts': done['accounts'], 'debits': done['debits'], 'credits': done['credits'], 'posted': may_post}}


def accounts_part():
    """The dollars by account code, as an answer declares them."""
    from apps.core.services.verbs import Holds
    return Holds('gl_journal', needed=True, shows={'name': 'account'})


def register() -> None:
    from apps.core.services.verbs import Holds, register_command
    worked_out = ('on_hand', 'cost', 'new_quantity', 'new_cost', 'change', 'value_change', 'account', 'reason')
    register_command('workorder', 'adjustment_preview', adjustment_preview,
                     says=('debits', 'credits', 'balanced', 'missing', 'stamp'), tells=('may_post',),
                     holds={'accounts': accounts_part(),
                            'lines': Holds('workorder_line', says=('line_id', 'ida_item'),
                                           shows={key: 'adjustment' for key in worked_out})},
                     # Done to work it out, and undone: a preview keeps nothing.
                     posts=('gl_journal', 'inventory_layer', 'products.inventorymovement', 'item'))
