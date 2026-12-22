"""Approved hours become invoice lines, and are marked billed (Bill, 2026-12-21, revision 6; Q473, Q479).

An entry is ready to bill (``_ready``) when it is billable, approved, not dismissed or flagged,
on no invoice, and holds hours. What an invoice takes from an entry is ``billed_hours``: typed
hours as typed, clock hours rounded to the company's ``time.round_minutes``.

Two ways onto an invoice:

- **order~to_invoice.** ``fill`` chooses each order line's ready entries, oldest first, whole,
  within what the order line has left, and sets the invoice line's quantity to their hours. The
  invoice is saved, and ``mark`` names its line on exactly the entries ``fill`` chose, so what is
  billed is what is locked. The order line's ``quantity.remaining`` falls (line_parent, Q473).
- **invoice~add_time.** ``invoice~time_waiting`` lists the ready entries meant for this invoice:
  the invoice itself, its customer, the customer's orders, or no destination. ``add_time`` puts the
  chosen ones on as one line per (item, order line); a line from an order line names it in
  ``refs.source.order_line_id``, so the order's remaining falls as well.

A late entry, approved after its invoice was made, waits alone for the next one (Q479), or an admin
applies it by hand to an invoice line already there (``invoice~apply_time``): the entry is marked
billed by that line and the line's quantity is the person's to set. The week shows the difference.

Release: when an invoice line is deleted, or its quantity set to 0 on an invoice not journalized,
its entries are let go through the door (``release``) and are ready to bill again.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, List, Tuple

HOURS = ('HR', 'HRS', 'HOUR', 'HOURS')
TIME_TRACKING = 'time-tracking'
CLEAR = {'mode': 'delete'}


def sells_hours(item) -> bool:
    """A service sold by the hour."""
    return item is not None and item.kind == item.KIND_SERVICE and str(item.uom or '').upper() in HOURS


def is_time(item) -> bool:
    """Work by our own people: hours, or a time item in another unit (a day, a flat visit)."""
    return sells_hours(item) or (item is not None and item.purpose == TIME_TRACKING)


def _ready():
    """Entries an invoice may bill: billable, approved, not dismissed or flagged, unbilled, hours > 0."""
    from apps.transactions.models import TimeEntry
    from apps.transactions.services.time_entry import FLAGGED
    return (TimeEntry.objects.filter(is_billable=True, is_dismissed=False, invoice_line__isnull=True,
                                     hours__gt=0, dt_approved__gt=0)
            .exclude(status=FLAGGED).order_by('dt_begin', 'id'))


def _hours(entries) -> Decimal:
    from apps.transactions.services.time_entry import billed_hours
    return sum((billed_hours(e) for e in entries), Decimal('0'))


def _that_fit(order_line_id: int, most) -> Tuple[list, Decimal, Decimal]:
    """(entries, their hours, the hours left out): the oldest whole entries within ``most``."""
    from apps.transactions.services.time_entry import billed_hours
    most, total, taken = Decimal(str(most)), Decimal('0'), []
    entries = list(_ready().filter(order_line_id=order_line_id).select_for_update(of=('self',)))
    for entry in entries:
        hours = billed_hours(entry)
        if total + hours > most:
            break
        taken.append(entry)
        total += hours
    return taken, total, _hours(entries) - total


def _waiting(order_line_id: int) -> Decimal:
    """Hours on this order line that nobody has approved yet."""
    from django.db.models import Q
    from apps.transactions.models import TimeEntry
    from apps.transactions.services.time_entry import FLAGGED
    return _hours(TimeEntry.objects.filter(Q(dt_approved=0) | Q(dt_approved__isnull=True), order_line_id=order_line_id,
                                           is_billable=True, is_dismissed=False, invoice_line__isnull=True)
                  .exclude(status=FLAGGED))


def _both_said(entries) -> str:
    """Q496: the days among these that hold both typed and clocked hours, for the person to check."""
    from apps.transactions.services.time_sheet import both
    cells = both(entries)
    if not cells:
        return ''
    days = '; '.join(f"{c['day']}: {c['typed']:g} typed and {c['clock']:g} clocked" for c in cells)
    return f' Check these days hold the same work only once: {days}'


def fill(lines: List[dict]) -> Tuple[List[dict], List[str], Dict[int, List[int]]]:
    """Each built invoice line of hours at its ready hours (0 when there are none), what the person
    should know, and {order_line_id: the entry ids chosen}, for ``mark``. Every other line is
    returned as it came."""
    from apps.transactions.models import OrderLine, TimeEntry
    ids = [((l.get('refs') or {}).get('source') or {}).get('order_line_id') for l in lines]
    held = {l.pk: l for l in OrderLine.objects.select_related('item_fk').filter(pk__in=[i for i in ids if i])}
    notes, chosen = [], {}
    for line, order_line_id in zip(lines, ids):
        source = held.get(order_line_id)
        quantity = line.get('quantity') or {}
        left = float(quantity.get('active') or 0)
        if source is None or left <= 0 or not sells_hours(source.item_fk):
            continue
        name = (source.item or {}).get('description') or source.item_fk.name or source.item_fk.ida
        if not TimeEntry.objects.filter(order_line_id=order_line_id).exists():
            notes.append(f'{name}: no time is recorded on this line, so all {left:g} hours left were invoiced. '
                         'Change the quantity if that is not what was worked.')
            continue
        entries, hours, over = _that_fit(order_line_id, left)
        chosen[order_line_id] = [e.pk for e in entries]
        line['quantity'] = {**quantity, 'active': float(hours), 'staged': float(hours)}
        said = f'{name}: {float(hours):g} approved hours invoiced' if hours else f'{name}: no approved hours to invoice'
        if over:
            said += (f'; {float(over):g} approved hours are beyond the {left:g} left on the order. '
                     'Raise the order line to bill them')
        waiting = _waiting(order_line_id)
        if waiting:
            said += f'; {float(waiting):g} hours are not approved yet'
        notes.append(said + '.' + _both_said(entries))
    return lines, notes, chosen


def mark(invoice, chosen: Dict[int, List[int]]) -> int:
    """Name each invoice line on the entries ``fill`` chose for its order line, which locks them."""
    count = 0
    for line in invoice.lines.all():
        source_id = ((line.refs or {}).get('source') or {}).get('order_line_id')
        for entry_id in chosen.get(int(source_id), []) if source_id else []:
            _bill(entry_id, line.pk)
            count += 1
    return count


def _bill(entry_id: int, invoice_line_id: int, **more) -> None:
    """The server's own act: the one who invoices need not be one who may edit time."""
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    save_record(Actor.system(source='command'), {'model_name': 'time_entry', 'id': entry_id},
                server_set={'invoice_line_id': invoice_line_id, **more})


def _for_invoice(invoice):
    """Ready entries meant for this invoice: it, its customer, the customer's orders, or nowhere yet."""
    from django.db.models import Q
    nowhere = Q(order_line__isnull=True, invoice_id__isnull=True, customer_id__isnull=True)
    mine = Q(invoice_id=invoice.pk)
    if invoice.customer_id:
        mine |= Q(customer_id=invoice.customer_id) | Q(order_line__order__customer_id=invoice.customer_id)
    return _ready().filter(nowhere | mine)


def time_waiting(ctx) -> Dict[str, Any]:
    """The ready hours this invoice may take. A read: writes nothing."""
    from apps.core.models import Action
    from apps.core.services.action_clock import action_name
    from apps.transactions.models import Project
    from apps.transactions.services.time_entry import billed_hours
    entries = list(_for_invoice(ctx.obj).select_related('contact', 'item', 'order_line__order'))
    projects = dict(Project.objects.filter(pk__in={e.project_id for e in entries if e.project_id}).values_list('pk', 'name'))
    actions = {a.pk: action_name(a) for a in Action.objects.filter(pk__in={e.action_id for e in entries if e.action_id})}
    return {'id': ctx.obj.pk, 'entries': [
        {'id': e.pk, 'source': e.source, 'dt_begin': e.dt_begin, 'hours': float(billed_hours(e)),
         'rate': float(e.rate), 'amount': float(e.amount), 'notes': e.notes, 'contact_id': e.contact_id,
         'person': e.contact.attention or e.contact.email,
         'project_id': e.project_id, 'project': projects.get(e.project_id, ''),
         'action_id': e.action_id, 'action': actions.get(e.action_id, ''),
         'item_id': e.item_id, 'item': (e.item.name or e.item.ida) if e.item else '',
         'order_line': e.order_line_id, 'order': e.order_line.order.ida if e.order_line_id else '',
         'destination': ('invoice' if e.invoice_id else 'order' if e.order_line_id
                         else 'customer' if e.customer_id else '')} for e in entries]}


def add_time(ctx) -> Dict[str, Any]:
    """Put chosen ready hours on this invoice, and lock them.

    {entries: [time_entry ids], item?: id}. One line per (item, order line): hours on an order line
    go at that line's item and price and name it in refs.source.order_line_id; the rest go at this
    customer's price for their time item. ``item`` says what hours recorded with no item are sold as.
    """
    from apps.core.services.door import Refused
    from apps.core.services.save import save_record
    from apps.products.models import Item
    from apps.products.services.price_resolver import flag_below_margin, resolve_price
    from apps.transactions.models import TimeEntry
    invoice, data = ctx.obj, ctx.data or {}
    if invoice.dt_journaled:
        raise Refused(409, 'invoice_journalized', 'This invoice is journalized and takes no more lines. '
                      'Put the hours on a new invoice.', {})
    try:
        ids = sorted({int(i) for i in data.get('entries') or []})
        other = int(data['item']) if data.get('item') else None
    except (TypeError, ValueError):
        raise Refused(400, 'time_entries_needed', 'Name the hours by their ids: entries, and item.', {})
    if not ids:
        raise Refused(400, 'time_entries_needed', 'Choose the hours to put on this invoice.', {})
    entries = list(TimeEntry.objects.select_for_update(of=('self',)).select_related('order_line__item_fk')
                   .filter(pk__in=ids).order_by('dt_begin', 'id'))
    if len(entries) != len(ids):
        raise Refused(404, 'time_entry_not_found', 'Some of those hours are no longer there. Read the list again.',
                      {'entries': [{'id': i} for i in sorted(set(ids) - {e.pk for e in entries})]})

    def refuse(which, status, code, message):
        if which:
            raise Refused(status, code, message, {'entries': [{'id': e.pk} for e in which]})
    refuse([e for e in entries if e.invoice_line_id], 409, 'time_already_billed',
           'Some of those hours are already on an invoice. Read the list again.')
    refuse([e for e in entries if not e.dt_approved], 409, 'time_not_approved',
           'Some of those hours are not approved yet. An admin approves them on My Week.')
    refuse([e for e in entries if not e.is_billable or e.is_dismissed or e.hours <= 0 or e.status == 'delete'],
           409, 'time_not_billable', 'Some of those hours are not billable. Mark their line billable on My Week.')
    meant = set(_for_invoice(invoice).filter(pk__in=ids).values_list('pk', flat=True))
    refuse([e for e in entries if e.pk not in meant], 409, 'time_elsewhere',
           'Some of those hours are meant for another invoice or customer. Change their destination on My Week first.')
    refuse([e for e in entries if not (e.order_line_id or e.item_id or other)], 400, 'time_needs_item',
           'Some of those hours name no time item. Say what they are sold as: item.')

    groups: Dict[tuple, list] = {}
    for entry in entries:
        key = (entry.order_line.item_fk_id, entry.order_line_id) if entry.order_line_id else (entry.item_id or other, None)
        groups.setdefault(key, []).append(entry)
    items = {i.pk: i for i in Item.objects.filter(pk__in={k[0] for k in groups if k[0]})}
    missing = {k[0] for k in groups} - set(items)
    if missing:
        raise Refused(400, 'time_item_not_found', f'There is no item {sorted(missing, key=str)[0]}.', {})
    lines, quotes, keys = [], [], list(groups)
    for item_id, order_line_id in keys:
        item, hours = items[item_id], _hours(groups[(item_id, order_line_id)])
        if not sells_hours(item):
            raise Refused(400, 'time_item_not_hours', f'{item.name or item.ida} is not sold by the hour. '
                          'Choose an item whose unit is HR.', {'item': {'id': item_id}})
        line = {'_dirty': True, 'item_fk_id': item_id,
                'item': {'id': item_id, 'item_id': item_id, 'ida_item': item.ida, 'description': item.name or item.ida},
                'quantity': {'active': float(hours)}}
        if order_line_id:
            source = groups[(item_id, order_line_id)][0].order_line
            line.update(price={'unit': float((source.price or {}).get('unit') or 0)},
                        cost={'unit': float((source.cost or {}).get('unit') or 0)},
                        refs={'source': {'order_line_id': order_line_id}})
        else:
            quote = resolve_price(item, customer_id=invoice.customer_id, qty=hours, level=invoice.price_level)
            quotes.append((item_id, quote))
            line.update(price={'unit': float(quote.price)}, cost={'unit': float(quote.unit_cost or 0)})
        lines.append(line)
    before = set(invoice.lines.values_list('pk', flat=True))
    result = save_record(ctx.actor, {'model_name': 'invoice', 'id': invoice.pk, 'lines': lines})
    made = list(result.obj.lines.exclude(pk__in=before).order_by('pk'))
    by_key = {}
    for line in made:
        source = ((line.refs or {}).get('source') or {}).get('order_line_id')
        by_key[(line.item_fk_id, int(source) if source else None)] = line.pk
    for key, group in groups.items():
        for entry in group:
            _bill(entry.pk, by_key[key])
    for item_id, quote in quotes:
        flag_below_margin(item_id, quote, invoice.customer_id)
    hours = float(_hours(entries))
    return {'id': invoice.pk, 'lines': sorted(by_key.values()), 'entries': len(entries), 'hours': hours,
            'messages': list(result.messages or []) + ([_both_said(entries).strip()] if _both_said(entries) else []),
            'process_note': f'invoice~add_time: {hours:g} approved hours on {len(made)} line(s)'}


def apply_time(ctx) -> Dict[str, Any]:
    """An admin applies late hours by hand to an invoice line already there (Q479 addendum).

    {entries: [ids], line: invoice_line id}. The entries are marked billed by that line, and
    approved if they were not: the admin applying them is deciding. The line's quantity is not
    changed: the person sets what the customer is charged, and the week shows the difference."""
    from apps.core.services import access
    from apps.core.services.action_clock import now_ms
    from apps.core.services.door import Refused
    from apps.transactions.models import TimeEntry
    invoice, data = ctx.obj, ctx.data or {}
    if not access.is_admin(ctx.actor):
        raise Refused(403, 'apply_needs_admin', 'Hours are applied to an invoice by hand by an admin.', {})
    try:
        ids = sorted({int(i) for i in data.get('entries') or []})
        line_id = int(data.get('line') or 0)
    except (TypeError, ValueError):
        raise Refused(400, 'apply_needs', 'Name the hours (entries) and the invoice line (line).', {})
    line = invoice.lines.filter(pk=line_id).first()
    if not ids or line is None:
        raise Refused(400, 'apply_needs', 'Name the hours (entries) and a line of this invoice (line).', {'line': line_id})
    entries = list(TimeEntry.objects.select_for_update(of=('self',)).filter(pk__in=ids))
    if len(entries) != len(ids):
        raise Refused(404, 'time_entry_not_found', 'Some of those hours are no longer there.', {})
    billed = [e.pk for e in entries if e.invoice_line_id]
    if billed:
        raise Refused(409, 'time_already_billed', 'Some of those hours are already on an invoice.', {'entries': billed})
    now = now_ms()
    for entry in entries:
        _bill(entry.pk, line.pk, **({} if entry.dt_approved else {'dt_approved': now}))
    hours = float(_hours(entries))
    return {'id': invoice.pk, 'line': line.pk, 'entries': len(entries), 'hours': hours,
            'process_note': f'invoice~apply_time: {hours:g} hours applied by hand to line {line.pk}'}


def register_time_billing() -> None:
    from apps.core.services.verbs import register_command
    register_command('invoice', 'time_waiting', time_waiting)
    register_command('invoice', 'add_time', add_time)
    register_command('invoice', 'apply_time', apply_time)


def release(invoice_line_id: int) -> int:
    """The invoice line is going, or bills nothing now: the hours it billed are ready to bill again.
    Through the entry's door, as the server; approval stands."""
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    from apps.transactions.models import TimeEntry
    ids = list(TimeEntry.objects.filter(invoice_line_id=invoice_line_id).values_list('pk', flat=True))
    for pk in ids:
        save_record(Actor.system(source='command'), {'model_name': 'time_entry', 'id': pk},
                    server_set={'invoice_line_id': CLEAR})
    return len(ids)


def labor_cost(lines) -> Dict[int, Decimal]:
    """{item_id: cost} of our people's time on these invoice lines, at each line's own cost."""
    cost: Dict[int, Decimal] = {}
    for line in lines:
        if is_time(line.item_fk):
            amount = Decimal(str((line.totals or {}).get('cost', 0) or 0)).quantize(Decimal('0.01'))
            cost[line.item_fk_id] = cost.get(line.item_fk_id, Decimal('0')) + amount
    return {k: v for k, v in cost.items() if v}
