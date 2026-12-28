"""Approved hours become invoice lines, and are marked billed (Bill, 2026-12-21, revision 6; Q473, Q479).

An entry is ready to bill (``_ready``) when it is billable, approved, not dismissed or flagged,
on no invoice, and holds hours. What an invoice takes from an entry is ``billed_hours``: typed
hours as typed, clock hours rounded to the company's ``time.round_minutes``.

Two ways onto an invoice:

- **order~to_invoice.** ``fill`` takes each order line's ready entries, every one (Q505), and sets
  the invoice line's quantity to their hours. The invoice is saved, and ``mark`` names its line on
  exactly the entries ``fill`` chose, so what is billed is what is locked. The order line's
  ``quantity.remaining`` falls (line_parent, Q473).
- **invoice~add_time.** ``invoice~time_waiting`` lists the ready entries meant for this invoice:
  the invoice itself, its customer, the customer's orders, or no destination. ``add_time`` puts the
  chosen ones on as one line per (item, order line); a line from an order line names it in
  ``refs.source.order_line_id``, so the order's remaining falls as well.

Overship (Q505; Bill: "the invoice increased the ordered quantity to match what was shipped. That
gave better order tracking"): when the hours billed pass what an order line has left, the order
line's ordered quantity is raised to match before the invoice is saved, through the order's save
door (and its Pending), so its remaining ends at 0, never below. ``note_raises`` then writes what
was raised, from what to what and by which invoice, in the order line's comments.process and
comments.public.

A late entry, approved after its invoice was made, waits alone for the next one (Q479), or anyone
who may edit time applies it by hand to an invoice line already there (``invoice~apply_time``,
Q506): the entry is marked billed by that line, approval is left as it was, and the line's quantity
is the person's to set. The week shows the difference.

Release: when an invoice line is deleted, or its quantity set to 0 on an invoice not journalized,
its entries are let go through the door (``release``) and are ready to bill again. Each entry keeps
which invoice let it go (``metadata.released``).

An hour is billed once, whatever line or invoice asks for it. ``refuse_hours_twice`` is the one place
that decides how many hours an invoice line may bill, and every save of an invoice line comes to it:
typed on a new line or an old one, copied with its invoice, and the lines To Invoice and Add Time
build. A line bills the hours locked to it, or being locked by the act that saves it (``locking``).
Anything above that is hours with no entry behind them, and stands only while there are no recorded
hours it could be (``recorded_elsewhere``). Recorded hours come onto a line only by To Invoice,
Add Time or ``invoice~apply_time``, which lock them to it.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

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


def _ready_on(order_line_id: int) -> Tuple[list, Decimal]:
    """(entries, their hours): every ready entry applied to this order line, oldest first (Q505: no cap).
    Hours reach an order only when applied (Bill, 2026-12-23)."""
    entries = list(_ready().filter(order_line_id=order_line_id, dt_applied__gt=0).select_for_update(of=('self',)))
    return entries, _hours(entries)


def _raise_order_line(order_line, hours) -> Optional[Tuple[float, float]]:
    """Q505: the hours billed pass what this order line has left, so its ordered quantity rises to
    match, through the order's save door like any other order line change. (was, now), or None."""
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    quantity = order_line.quantity or {}
    remaining = Decimal(str(quantity.get('remaining') or 0))
    if Decimal(str(hours)) <= remaining:
        return None
    was = Decimal(str(quantity.get('active') or 0))
    now = was + Decimal(str(hours)) - remaining
    save_record(Actor.system(source='command'), {'model_name': 'order', 'id': order_line.order_id, 'lines': [
        {'_dirty': True, 'id': order_line.pk, 'quantity': {'active': float(now)}}]})
    return float(was), float(now)


def note_raises(invoice, raised: Dict[int, Tuple[float, float]]) -> None:
    """What was raised, from what to what and by which invoice, on each order line (Q505)."""
    from apps.core.services.comment_stamp import append_comment
    from apps.transactions.models import OrderLine
    name = invoice.ida or f'invoice {invoice.pk}'
    for line in OrderLine.objects.filter(pk__in=list(raised)):
        was, now = raised[line.pk]
        key = f'overship-{invoice.pk}-{line.pk}'
        append_comment(line, 'process', f'Ordered quantity raised from {was:g} to {now:g} by {name}: it billed '
                       f'{now - was:g} approved hours more than the order had left (Q505).',
                       source='time_billing', key=key, data={'from': was, 'to': now, 'invoice_id': invoice.pk})
        append_comment(line, 'public', f'Ordered quantity raised from {was:g} to {now:g} to match the hours '
                       f'billed on {name}.', source='time_billing', key=key)
        OrderLine.objects.filter(pk=line.pk).update(comments=line.comments)


def undo_raise(invoice_line) -> Optional[Tuple[float, float]]:
    """Q515: this invoice line is released or deleted, so the order line it came from drops back by
    exactly the raise its invoice made (``note_raises``), once, with a comments.process note.
    Call it once the line no longer bills, so the order's remaining counts it out. (was, now), or None."""
    from apps.core.services.comment_stamp import append_comment
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    from apps.transactions.models import OrderLine
    source = ((invoice_line.refs or {}).get('source') or {}).get('order_line_id')
    order_line = OrderLine.objects.filter(pk=int(source)).first() if source else None
    if order_line is None:
        return None
    key = f'overship-{invoice_line.invoice_id}-{order_line.pk}'
    process = (order_line.comments or {}).get('process') or []
    raised = next((e.get('data') or {} for e in process if isinstance(e, dict) and e.get('key') == key), None)
    if not raised or any(isinstance(e, dict) and e.get('key') == f'{key}-undone' for e in process):
        return None
    rise = Decimal(str(raised.get('to') or 0)) - Decimal(str(raised.get('from') or 0))
    was = Decimal(str((order_line.quantity or {}).get('active') or 0))
    now = max(was - rise, Decimal('0'))
    save_record(Actor.system(source='command'), {'model_name': 'order', 'id': order_line.order_id, 'lines': [
        {'_dirty': True, 'id': order_line.pk, 'quantity': {'active': float(now)}}]})
    order_line.refresh_from_db()
    from apps.transactions.models import Invoice
    name = Invoice.objects.filter(pk=invoice_line.invoice_id).values_list('ida', flat=True).first() \
        or f'invoice {invoice_line.invoice_id}'
    append_comment(order_line, 'process', f'Ordered quantity lowered from {float(was):g} to {float(now):g}: the '
                   f'line on {name} that raised it was released, so its raise of {float(rise):g} is undone (Q515).',
                   source='time_billing', key=f'{key}-undone',
                   data={'from': float(was), 'to': float(now), 'invoice_id': invoice_line.invoice_id})
    OrderLine.objects.filter(pk=order_line.pk).update(comments=order_line.comments)
    return float(was), float(now)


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


def fill(lines: List[dict]) -> Tuple[List[dict], List[str], Dict[int, List[int]], Dict[int, Tuple[float, float]]]:
    """Each built invoice line of hours at its ready hours (0 when there are none), what the person
    should know, {order_line_id: the entry ids chosen} for ``mark``, and {order_line_id: (was, now)}
    for ``note_raises``: the order lines raised because their hours passed what was left (Q505).
    Every other line is returned as it came."""
    from apps.transactions.models import OrderLine, TimeEntry
    ids = [((l.get('refs') or {}).get('source') or {}).get('order_line_id') for l in lines]
    held = {l.pk: l for l in OrderLine.objects.select_related('item_fk').filter(pk__in=[i for i in ids if i])}
    notes, chosen, raised = [], {}, {}
    for line, order_line_id in zip(lines, ids):
        source = held.get(order_line_id)
        quantity = line.get('quantity') or {}
        left = float(quantity.get('active') or 0)
        if source is None or not sells_hours(source.item_fk):
            continue
        has_time = TimeEntry.objects.filter(order_line_id=order_line_id).exists()
        if left <= 0 and not has_time:
            continue
        name = (source.item or {}).get('description') or source.item_fk.name or source.item_fk.ida
        if not has_time:
            notes.append(f'{name}: no time is recorded on this line, so all {left:g} hours left were invoiced. '
                         'Change the quantity if that is not what was worked.')
            continue
        entries, hours = _ready_on(order_line_id)
        chosen[order_line_id] = [e.pk for e in entries]
        line['quantity'] = {**quantity, 'active': float(hours), 'staged': float(hours)}
        said = f'{name}: {float(hours):g} approved hours invoiced' if hours else f'{name}: no approved hours to invoice'
        rise = _raise_order_line(source, hours) if hours else None
        if rise:
            raised[order_line_id] = rise
            said += f'; the order had {left:g} left, so its quantity was raised from {rise[0]:g} to {rise[1]:g}'
        waiting = _waiting(order_line_id)
        if waiting:
            said += f'; {float(waiting):g} hours are not approved yet'
        unapplied = _hours(_ready().filter(order_line_id=order_line_id, dt_applied=0))
        if unapplied:
            said += f'; {float(unapplied):g} approved hours are not applied yet (Apply on My Week, or Add Time here)'
        notes.append(said + '.' + _both_said(entries))
    return lines, notes, chosen, raised


def filled(chosen: Dict[int, List[int]]) -> Dict[tuple, Decimal]:
    """The hours ``fill`` chose, as ``locking`` takes them."""
    from apps.transactions.models import OrderLine, TimeEntry
    items = dict(OrderLine.objects.filter(pk__in=list(chosen)).values_list('pk', 'item_fk_id'))
    return {(items[pk], pk): _hours(TimeEntry.objects.filter(pk__in=ids)) for pk, ids in chosen.items()}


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
    """Ready hours Add Time offers on an invoice: those meant for this invoice or for its customer (Q534,
    Bill 2026-12-23: "only approved, unassigned times matching a customer's ida"). Hours meant for an
    order go through the order; hours meant nowhere are not guessed at."""
    from django.db.models import Q
    mine = Q(invoice_id=invoice.pk)
    if invoice.customer_id:
        mine |= Q(customer_id=invoice.customer_id)
    return _ready().filter(mine, dt_applied=0)


def _for_order(order):
    """Ready hours an order's Add Time offers: approved, not yet applied, meant for this order or for its
    customer (Q534)."""
    from django.db.models import Q
    mine = Q(order_line__order_id=order.pk)
    if order.customer_id:
        mine |= Q(customer_id=order.customer_id)
    return _ready().filter(mine, dt_applied=0)


def _listed(entries) -> list:
    from apps.core.models import Action
    from apps.core.services.action_clock import action_name
    from apps.transactions.models import Project
    from apps.transactions.services.time_entry import billed_hours
    from apps.transactions.models import Invoice
    entries = list(entries.select_related('contact', 'item', 'order_line__order'))
    invoices = dict(Invoice.objects.filter(pk__in={e.invoice_id for e in entries if e.invoice_id}).values_list('pk', 'ida'))
    projects = dict(Project.objects.filter(pk__in={e.project_id for e in entries if e.project_id}).values_list('pk', 'name'))
    actions = {a.pk: action_name(a) for a in Action.objects.filter(pk__in={e.action_id for e in entries if e.action_id})}
    return [{'id': e.pk, 'source': e.source, 'dt_begin': e.dt_begin, 'hours': float(billed_hours(e)),
             'rate': float(e.rate), 'amount': float(e.amount), 'notes': e.notes, 'contact_id': e.contact_id,
             'person': e.contact.attention or e.contact.email,
             'project_id': e.project_id, 'project': projects.get(e.project_id, ''),
             'action_id': e.action_id, 'action': actions.get(e.action_id, ''),
             'item_id': e.item_id, 'item': (e.item.name or e.item.ida) if e.item else '',
             'order_line': e.order_line_id, 'order': e.order_line.order.ida if e.order_line_id else '',
             'order_id': e.order_line.order_id if e.order_line_id else None,
             'invoice_id': e.invoice_id, 'invoice': invoices.get(e.invoice_id, ''),
             'is_applied': bool(e.dt_applied),
             'destination': ('invoice' if e.invoice_id else 'order' if e.order_line_id
                             else 'customer' if e.customer_id else '')} for e in entries]


def _elsewhere(doc, is_order: bool):
    """Approved, unbilled hours for this document's customer aimed at another of its orders or invoices:
    shown, not taken, so the right document can be opened (Bill, 2026-12-23: "it is nice to see
    unassigned, so the correct document can be opened")."""
    from django.db.models import Q
    if not doc.customer_id:
        return _ready().none()
    from apps.transactions.models import Invoice
    other = Q(order_line__order__customer_id=doc.customer_id) | Q(
        invoice_id__in=Invoice.objects.filter(customer_id=doc.customer_id).values('pk'))
    here = Q(order_line__order_id=doc.pk) if is_order else Q(invoice_id=doc.pk)
    return _ready().filter(other).exclude(here)


def time_waiting(ctx) -> Dict[str, Any]:
    """The ready hours this invoice or order may take, and (``elsewhere``) the customer's hours aimed at
    its other documents, each naming that document. A read: writes nothing."""
    is_order = ctx.model_key == 'order'
    pick = _for_order if is_order else _for_invoice
    return {'id': ctx.obj.pk, 'entries': _listed(pick(ctx.obj)),
            'elsewhere': _listed(_elsewhere(ctx.obj, is_order))}


def add_time_to_order(ctx) -> Dict[str, Any]:
    """An order's Add Time: chosen hours for this order or its customer applied to it (Q534). {entries,
    item?}: item names the work of hours that name none and sit on no line of this order."""
    from apps.core.services.door import Refused
    try:
        ids = sorted({int(i) for i in (ctx.data or {}).get('entries') or []})
    except (TypeError, ValueError):
        raise Refused(400, 'time_entries_needed', 'Name the hours by their ids: entries.', {})
    if not ids:
        raise Refused(400, 'time_entries_needed', 'Choose the hours to put on this order.', {})
    from apps.core.services.verbs import changeable
    entries = list(_for_order(ctx.obj).filter(pk__in=ids)
                   .filter(pk__in=changeable(ctx.actor, 'time_entry').values('pk'))
                   .select_related('item', 'order_line')
                   .select_for_update(of=('self',)).order_by('dt_begin', 'id'))
    if len(entries) != len(ids):
        raise Refused(409, 'time_elsewhere', 'Some of those hours are not approved, are already applied, or are '
                      'meant elsewhere. Read the list again.', {'entries': sorted(set(ids) - {e.pk for e in entries})})
    item = None
    if (ctx.data or {}).get('item'):
        from apps.products.models import Item
        item = Item.objects.filter(pk=int(ctx.data['item'])).first()
        if item is None:
            raise Refused(400, 'time_line_needs_item', 'That time item was not found.', {})
    done = apply_to_order(entries, ctx.obj, item=item)
    hours = float(sum(e.hours for e in entries))
    return {'id': ctx.obj.pk, 'entries': len(entries), 'hours': hours, 'lines': done['lines'],
            'messages': [f'{hours:g} hours applied to {ctx.obj.ida}. To bill them: Workflow → To Invoice.'],
            'process_note': f'order~add_time: {hours:g} hours on {len(done["lines"])} line(s)'}


#: Hours that go to another document than the one they are being put on.
ELSEWHERE = (409, 'time_elsewhere', 'Some of those hours are meant for another invoice or customer. '
             'Change their destination on My Week first.')


def _refuse_hours(which, status: int, code: str, message: str) -> None:
    from apps.core.services.door import Refused
    if which:
        raise Refused(status, code, message, {'entries': [{'id': e.pk} for e in which]})


def _takes_hours(invoice) -> None:
    """A journalized invoice does not change, by Add Time or by hand (Q567)."""
    from apps.core.services.door import Refused
    if invoice.dt_journaled:
        raise Refused(409, 'invoice_journalized', 'This invoice is journalized and takes no more hours. '
                      'Put the hours on a new invoice.', {})


def _can_be_billed(entries) -> None:
    """What Add Time and applying by hand both ask of hours, whoever chose them (Q567)."""
    from apps.transactions.services.time_entry import FLAGGED
    _refuse_hours([e for e in entries if e.invoice_line_id], 409, 'time_already_billed',
                  'Some of those hours are already on an invoice. Read the list again.')
    _refuse_hours([e for e in entries if e.source == 'clock' and e.dt_end is None], 409, 'time_still_running',
                  'A clock among those hours is still running. Stop it first.')
    _refuse_hours([e for e in entries if not e.is_billable or e.is_dismissed or e.hours <= 0 or e.status == FLAGGED],
                  409, 'time_not_billable', 'Some of those hours are not billable. Mark their line billable on My Week.')


def _meant_elsewhere(invoice, entry) -> bool:
    """Hours that name another invoice, or another customer's order or account. Hours meant for this
    customer's order may be put here by hand; hours that go nowhere yet may be too."""
    if entry.invoice_id:
        return entry.invoice_id != invoice.pk
    customer = entry.order_line.order.customer_id if entry.order_line_id else entry.customer_id
    return bool(customer) and customer != invoice.customer_id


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
    invoice, data = ctx.obj, ctx.data or {}
    _takes_hours(invoice)
    try:
        ids = sorted({int(i) for i in data.get('entries') or []})
        other = int(data['item']) if data.get('item') else None
    except (TypeError, ValueError):
        raise Refused(400, 'time_entries_needed', 'Name the hours by their ids: entries, and item.', {})
    if not ids:
        raise Refused(400, 'time_entries_needed', 'Choose the hours to put on this invoice.', {})
    from apps.core.services.verbs import changeable
    entries = list(changeable(ctx.actor, 'time_entry').select_for_update(of=('self',))
                   .select_related('order_line__item_fk').filter(pk__in=ids).order_by('dt_begin', 'id'))
    if len(entries) != len(ids):
        raise Refused(404, 'time_entry_not_found', 'Some of those hours are no longer there. Read the list again.',
                      {'entries': [{'id': i} for i in sorted(set(ids) - {e.pk for e in entries})]})

    _can_be_billed(entries)
    refuse = _refuse_hours
    refuse([e for e in entries if not e.dt_approved], 409, 'time_not_approved',
           'Some of those hours are not approved yet. An admin approves them on My Week.')
    meant = set(_for_invoice(invoice).filter(pk__in=ids).values_list('pk', flat=True))
    refuse([e for e in entries if e.pk not in meant], *ELSEWHERE)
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
    raised: Dict[int, Tuple[float, float]] = {}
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
            rise = _raise_order_line(source, hours)
            if rise:
                raised[order_line_id] = rise
            line.update(price={'unit': float((source.price or {}).get('unit') or 0)},
                        cost={'unit': float((source.cost or {}).get('unit') or 0)},
                        refs={'source': {'order_line_id': order_line_id}})
        else:
            quote = resolve_price(item, customer_id=invoice.customer_id, qty=hours, level=invoice.price_level)
            quotes.append((item_id, quote))
            line.update(price={'unit': float(quote.price)}, cost={'unit': float(quote.unit_cost or 0)})
        lines.append(line)
    before = set(invoice.lines.values_list('pk', flat=True))
    # The lines are built here, cost included: nobody typed it, so nobody is told it was not saved.
    with locking({key: _hours(group) for key, group in groups.items()}):
        result = save_record(ctx.actor, {'model_name': 'invoice', 'id': invoice.pk, 'lines': lines},
                             lines_cost_is_servers=True)
    made = list(result.obj.lines.exclude(pk__in=before).order_by('pk'))
    by_key = {}
    for line in made:
        source = ((line.refs or {}).get('source') or {}).get('order_line_id')
        by_key[(line.item_fk_id, int(source) if source else None)] = line.pk
    for key, group in groups.items():
        for entry in group:
            _bill(entry.pk, by_key[key])
    note_raises(result.obj, raised)
    for item_id, quote in quotes:
        flag_below_margin(item_id, quote, invoice.customer_id)
    hours = float(_hours(entries))
    return {'id': invoice.pk, 'lines': sorted(by_key.values()), 'entries': len(entries), 'hours': hours,
            'messages': list(result.messages or []) + ([_both_said(entries).strip()] if _both_said(entries) else []),
            'process_note': f'invoice~add_time: {hours:g} approved hours on {len(made)} line(s)'}


def apply_time(ctx) -> Dict[str, Any]:
    """Anyone who may edit time applies late hours by hand to an invoice line already there (Q479
    addendum; Q506, Bill: "If they make a mistake, they need to fix it. If we require admin, they
    will give admin authority to everyone.").

    {entries: [ids], line: invoice_line id}. The entries are marked billed by that line. Approval is
    left as it was: approving is an admin's, and separate. The rest is as Add Time asks (Q567: a
    journalized invoice takes none; the hours are billable, unbilled and meant for no one else). The line's quantity is not changed: the
    person sets what the customer is charged, and the week shows the difference."""
    from apps.core.services.door import Refused
    from apps.core.services.verbs import changeable
    invoice, data = ctx.obj, ctx.data or {}
    _takes_hours(invoice)
    try:
        ids = sorted({int(i) for i in data.get('entries') or []})
        line_id = int(data.get('line') or 0)
    except (TypeError, ValueError):
        raise Refused(400, 'apply_needs', 'Name the hours (entries) and the invoice line (line).', {})
    line = invoice.lines.filter(pk=line_id).first()
    if not ids or line is None:
        raise Refused(400, 'apply_needs', 'Name the hours (entries) and a line of this invoice (line).', {'line': line_id})
    entries = list(changeable(ctx.actor, 'time_entry').select_for_update(of=('self',))
                   .select_related('order_line__order').filter(pk__in=ids))
    if len(entries) != len(ids):
        raise Refused(404, 'time_entry_not_found', 'Some of those hours are no longer there.', {})
    _can_be_billed(entries)
    _refuse_hours([e for e in entries if _meant_elsewhere(invoice, e)], *ELSEWHERE)
    for entry in entries:
        _bill(entry.pk, line.pk)
    hours = float(_hours(entries))
    return {'id': invoice.pk, 'line': line.pk, 'entries': len(entries), 'hours': hours,
            'process_note': f'invoice~apply_time: {hours:g} hours applied by hand to line {line.pk}'}


def _may_edit_time(actor) -> bool:
    """Whoever may type hours may send them to an order, though their role does not edit orders: the
    line is found, or added at 0, by the system (time_line)."""
    from apps.core.services.role_filter import get_user_filter_config
    return actor.kind == 'user' and bool((get_user_filter_config(actor, 'time_entry') or {}).get('edit'))


def _line_for(order, item, who: str):
    """(The order's first line of this item, whether it was added): a line of the item is added at
    quantity 0 and the customer's price, marked metadata.time_line, with a process note (Q529)."""
    from apps.core.services.comment_stamp import append_comment
    from apps.core.services.door import Actor, Refused
    from apps.core.services.save import save_record
    from apps.products.services.price_resolver import resolve_price
    from apps.transactions.models import OrderLine
    if not sells_hours(item):
        raise Refused(400, 'time_item_not_hours', f'{item.name or item.ida} is not sold by the hour, so its time '
                      'is not billed on an order. Send it to an invoice or the customer.', {'item': {'id': item.pk}})
    line = OrderLine.objects.filter(order_id=order.pk, item_fk_id=item.pk).order_by('line_number', 'pk').first()
    if line is not None:
        return line, False
    if order.dt_journaled:
        raise Refused(409, 'order_journalized', f'{order.ida} is journalized and takes no new line for '
                      f'{item.name or item.ida}. Send the hours to an invoice or the customer.', {})
    quote = resolve_price(item, customer_id=order.customer_id, qty=1, level=order.price_level)
    before = set(order.lines.values_list('pk', flat=True))
    save_record(Actor.system(source='command'), {'model_name': 'order', 'id': order.pk, 'lines': [{
        '_dirty': True, 'item_fk_id': item.pk,
        'item': {'id': item.pk, 'item_id': item.pk, 'ida_item': item.ida, 'description': item.name or item.ida},
        'quantity': {'active': 0}, 'price': {'unit': float(quote.price)}, 'cost': {'unit': float(quote.unit_cost or 0)}}]})
    line = OrderLine.objects.filter(order_id=order.pk).exclude(pk__in=before).order_by('pk').first()
    append_comment(line, 'process', f'Line added for {item.name or item.ida} hours sent to {order.ida} by {who}; '
                   'its quantity holds the hours applied to it (Q529).',
                   source='time_billing', key=f'time-line-{line.pk}', data={'item_id': item.pk})
    # metadata.time_line: this line exists for hours, so its quantity follows them (cover_order_line).
    OrderLine.objects.filter(pk=line.pk).update(comments=line.comments,
                                                metadata={**(line.metadata or {}), 'time_line': True})
    line.refresh_from_db()
    return line, True


def _who(actor) -> str:
    user = getattr(actor, 'user', None)
    return (getattr(user, 'attention', '') or getattr(user, 'email', '') or 'someone') if user else 'the system'


def time_line(ctx) -> Dict[str, Any]:
    """The order line that hours of this item go to on this order (Q529, Bill 2026-12-23: "It should never
    name a line from another so or inv"). {item: id}. My Week names only the order; the line is the order's
    first line of that item, added at 0 when there is none. Its quantity changes only when hours are
    applied (Apply on My Week, or the order's Add Time)."""
    from apps.core.services.door import Refused
    from apps.products.models import Item
    try:
        item = Item.objects.get(pk=int((ctx.data or {}).get('item') or 0))
    except (TypeError, ValueError, Item.DoesNotExist):
        raise Refused(400, 'time_line_needs_item', 'Say which time item the hours are: item.', {})
    line, created = _line_for(ctx.obj, item, _who(ctx.actor))
    return {'id': ctx.obj.pk, 'order_line': line.pk, 'line_number': line.line_number, 'created': created,
            **({'process_note': f'order~time_line: line {line.line_number} added for {item.ida}'} if created else {})}


def apply_to_order(entries, order, item=None) -> Dict[str, Any]:
    """Approved hours onto an order (Bill, 2026-12-23: "We apply to the order"): each entry to the order's
    line of its item, stamped dt_applied, so it is locked on My Week and To Invoice may bill it; the lines
    then hold the hours (cover_order_line). Through the entry's door, as the server. A journalized order
    takes none: its lines no longer change and it makes no invoice, so hours locked to it are never billed."""
    from django.utils import timezone
    from apps.core.services.door import Actor, Refused
    from apps.core.services.save import save_record
    if order.dt_journaled:
        raise Refused(409, 'order_journalized', f'{order.ida} is journalized and takes no more hours. '
                      'On My Week, send the hours to another order, an invoice or the customer.', {})
    now = int(timezone.now().timestamp() * 1000)
    lines = {}
    for entry in entries:
        line = entry.order_line if entry.order_line_id and entry.order_line.order_id == order.pk else None
        if line is None:
            named = entry.item or (entry.order_line.item_fk if entry.order_line_id else None) or item
            if named is None:
                raise Refused(400, 'time_needs_item', 'Some of those hours name no time item, so no order line '
                              'can take them. Say what the work is on My Week.', {'entries': [{'id': entry.pk}]})
            line = lines.get(named.pk) or _line_for(order, named, 'Add Time')[0]
        lines[line.item_fk_id] = line
        save_record(Actor.system(source='command'), {'model_name': 'time_entry', 'id': entry.pk}, server_set={
            'order_line_id': line.pk, 'customer_id': CLEAR, 'invoice_id': CLEAR, 'dt_applied': now})
    for line in lines.values():
        cover_order_line(line.pk)
    return {'order': order.ida, 'lines': sorted(l.pk for l in lines.values())}


def cover_order_line(order_line_id: int) -> Optional[Tuple[float, float]]:
    """An order line holds the hours applied to it (Q529, Bill: "add sum into an existing line for that
    item"): a line added for hours (metadata.time_line) holds exactly them, never below what is invoiced,
    with a process note. A line with an ordered quantity of its own is raised to the hours once they pass
    it, never added on top, with the overship notes (Q531, Bill 2026-12-23: "raise to 9": 6 quoted, 9
    worked becomes 9). A journalized order is left as it is. (was, now), or None."""
    from django.db.models import Q
    from apps.core.services.comment_stamp import append_comment
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    from apps.transactions.models import InvoiceLine, OrderLine, TimeEntry
    line = OrderLine.objects.select_related('order').filter(pk=order_line_id).first()
    if line is None or line.order.dt_journaled:
        return None
    added = (line.metadata or {}).get('time_line')
    from apps.transactions.services.time_entry import billed_hours
    # The hours as an invoice takes them (clock hours rounded): one count for the line and the invoice.
    hours = sum((billed_hours(e) for e in TimeEntry.objects.filter(
        order_line_id=order_line_id, is_billable=True, is_dismissed=False, hours__gt=0)
        .filter(Q(dt_applied__gt=0) | Q(invoice_line__isnull=False)).exclude(status='delete')), Decimal('0'))
    was = Decimal(str((line.quantity or {}).get('active') or 0))
    if added:
        invoiced = sum((Decimal(str((l.quantity or {}).get('active') or 0)) for l in
                        InvoiceLine.objects.filter(refs__source__order_line_id=order_line_id)), Decimal('0'))
        now = max(hours, invoiced)
    else:
        now = max(was, hours)                     # Q531: raised to the hours once they pass it, never added on top
    if now == was:
        return None
    save_record(Actor.system(source='command'), {'model_name': 'order', 'id': line.order_id, 'lines': [
        {'_dirty': True, 'id': line.pk, 'quantity': {'active': float(now)}}]})
    line.refresh_from_db()
    key = f'hours-{line.pk}-{float(was):g}-{float(now):g}'
    if added:
        append_comment(line, 'process', f'Quantity {float(was):g} → {float(now):g}: the hours applied to this line '
                       f'(Q529).', source='time_billing', key=key, data={'from': float(was), 'to': float(now)})
    else:                                         # the overship note (Q505), raised by the hours applied
        append_comment(line, 'process', f'Ordered quantity raised from {float(was):g} to {float(now):g} by the '
                       f'hours applied: {float(now - was):g} approved hours more than the order had (Q531).',
                       source='time_billing', key=key, data={'from': float(was), 'to': float(now)})
        append_comment(line, 'public', f'Ordered quantity raised from {float(was):g} to {float(now):g} to match '
                       f'the hours worked.', source='time_billing', key=key)
    OrderLine.objects.filter(pk=line.pk).update(comments=line.comments)
    return float(was), float(now)


def hours_lines(order_id: int) -> set:
    """Order lines of this order that sell hours and hold approved, unbilled hours: To Invoice takes them
    even with nothing left to ship (a line added for hours starts at 0; Q529)."""
    from apps.transactions.models import OrderLine
    ready = set(_ready().filter(order_line__order_id=order_id, dt_applied__gt=0).values_list('order_line_id', flat=True))
    return {l.pk for l in OrderLine.objects.select_related('item_fk').filter(pk__in=ready) if sells_hours(l.item_fk)}


def register_time_billing() -> None:
    from apps.core.services.verbs import Holds, register_command
    # One hour as _listed gives it: a time entry. The names beside its ids are of what the ids
    # name, so each leaves with the id's leaf. An employee's hours, rate and notes went to a rep,
    # who reads no time entry (review change 6).
    shows = {'person': 'contact_id', 'project': 'project_id', 'action': 'action_id', 'item': 'item_id',
             'order': 'order_line_id', 'order_id': 'order_line_id', 'invoice': 'invoice_id',
             'is_applied': 'dt_applied', 'destination': 'customer_id'}
    waiting = Holds('time_entry', by='id', needed=True, shows=shows)
    # Hours aimed at the customer's other documents: only those documents the caller may open.
    elsewhere = Holds('time_entry', by='id', shows=shows, names={'order_id': 'order', 'invoice_id': 'invoice'})
    # A refusal names, by id, the hours the caller asked for that cannot be taken, and the item.
    asked = Holds('time_entry', holds={'entries': Holds('time_entry', says=('id',)), 'item': Holds('item', says=('id',))})
    register_command('order', 'time_line', time_line, admit=_may_edit_time,
                     says=('order_line', 'line_number', 'created'), refused=asked)
    register_command('order', 'time_waiting', time_waiting, holds={'entries': waiting, 'elsewhere': elsewhere})
    # Add Time bills hours the caller chose: theirs to change by a save, or not theirs to apply.
    register_command('order', 'add_time', add_time_to_order, says=('entries', 'hours', 'lines', 'messages'),
                     writes=('time_entry',), posts=('action', 'item'), refused=asked)
    register_command('invoice', 'time_waiting', time_waiting, holds={'entries': waiting, 'elsewhere': elsewhere})
    register_command('invoice', 'add_time', add_time, says=('entries', 'hours', 'lines', 'messages'),
                     writes=('time_entry',), posts=('action', 'item'), refused=asked)
    register_command('invoice', 'apply_time', apply_time, says=('line', 'entries', 'hours'),
                     writes=('time_entry',), refused=asked)


def release(invoice_line) -> int:
    """The invoice line is going, or bills nothing now: the hours it billed are ready to bill again.
    Through the entry's door, as the server; approval stands. Each entry keeps that this invoice billed
    it once, so the hours are not typed back there while they are billed, or can be, elsewhere."""
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    entries = list(invoice_line.time_entries.all())
    remember(entries, invoice_line)
    for entry in entries:
        save_record(Actor.system(source='command'), {'model_name': 'time_entry', 'id': entry.pk},
                    server_set={'invoice_line_id': CLEAR})
    return len(entries)


def remember(entries, invoice_line) -> None:
    """On each entry (metadata.released, which no payload writes): the line that let it go, or was copied
    from one that bills it, with that line's invoice and item."""
    from apps.transactions.models import TimeEntry
    from apps.transactions.models.base_line_model import line_item_id
    let_go = {'invoice': invoice_line.invoice_id, 'line': invoice_line.pk, 'item': line_item_id(invoice_line)}
    for entry in entries:
        noted = list((entry.metadata or {}).get('released') or [])
        if let_go not in noted:
            entry.metadata = {**(entry.metadata or {}), 'released': [*noted, let_go]}
            TimeEntry.objects.filter(pk=entry.pk).update(metadata=entry.metadata)


#: The hours the running act is about to lock, {(item id, order line id or None): hours}. Its lines
#: are saved first, because an entry is locked to a line that exists.
_LOCKING: ContextVar[Dict[tuple, Decimal]] = ContextVar('hours_being_locked', default={})


@contextmanager
def locking(hours: Dict[tuple, Decimal]):
    token = _LOCKING.set(hours)
    try:
        yield
    finally:
        _LOCKING.reset(token)


def _source_id(line, key: str) -> Optional[int]:
    source = ((line.refs or {}).get('source') or {}) if isinstance(line.refs, dict) else {}
    try:
        return int(source.get(key) or 0) or None
    except (TypeError, ValueError, AttributeError):
        return None


def _hours_item(line):
    """The item of a line that sells hours, or None."""
    from apps.products.models import Item
    from apps.transactions.models.base_line_model import line_item_id
    item_id = line_item_id(line)
    item = Item.objects.filter(pk=item_id).first() if item_id else None
    return item if sells_hours(item) else None


def recorded_elsewhere(line, item, waiting: bool = True) -> list:
    """The recorded hours a quantity on this invoice line could be, that are not locked to it:

    - hours this invoice once billed as this item, or this line did, wherever they are now and whatever
      they are marked: they are billed on another line, or can be;
    - hours locked to another line of this invoice that charges fewer than it holds: that line can be
      raised to them;
    - unbilled billable hours of this item, approved or not: those on the order line this line came from,
      or, for a line that came from none, any of this customer's. Not asked with ``waiting`` False.
    """
    from django.db.models import Q
    from apps.transactions.models import TimeEntry
    found = Q(metadata__released__contains=[{'invoice': line.invoice_id, 'item': item.pk}])
    if line.pk:
        found |= Q(metadata__released__contains=[{'line': line.pk}])
    short = [other.pk for other in line.invoice.lines.filter(item_fk_id=item.pk, time_entries__isnull=False)
             .exclude(pk=line.pk).distinct()
             if Decimal(str((other.quantity or {}).get('active') or 0)) < _hours(other.time_entries.all())]
    found |= Q(invoice_line_id__in=short)
    if waiting:
        found |= Q(pk__in=_unbilled_for(line, item).values('pk'))
    entries = TimeEntry.objects.filter(found)
    if line.pk:
        entries = entries.exclude(invoice_line_id=line.pk)
    return list(entries.select_related('invoice_line__invoice', 'order_line__order').order_by('dt_begin', 'id'))


def _unbilled_for(line, item):
    """Unbilled billable hours, approved or not, that this invoice line's quantity could be."""
    from django.db.models import Q
    from apps.transactions.models import Invoice, OrderLine, TimeEntry
    from apps.transactions.services.time_entry import FLAGGED
    customer = line.invoice.customer_id
    order_line = OrderLine.objects.filter(pk=_source_id(line, 'order_line_id') or 0, item_fk_id=item.pk,
                                          order__customer_id=customer).first()
    if order_line is not None:
        meant = Q(order_line_id=order_line.pk)
    else:
        meant = Q(item_id=item.pk, order_line__isnull=True, invoice_id=line.invoice_id)
        if customer:
            meant |= Q(order_line__item_fk_id=item.pk, order_line__order__customer_id=customer) | (
                Q(item_id=item.pk, order_line__isnull=True) & (Q(customer_id=customer) | Q(
                    invoice_id__in=Invoice.objects.filter(customer_id=customer).values('pk'))))
    return TimeEntry.objects.filter(meant, is_billable=True, is_dismissed=False, invoice_line__isnull=True,
                                    hours__gt=0).exclude(status=FLAGGED)


def _quoted(line, item) -> Decimal:
    """Hours agreed on the quote line this line was made from: an amount agreed, not hours recorded."""
    from apps.transactions.models import QuoteLine
    quote_line = QuoteLine.objects.filter(pk=_source_id(line, 'quote_line_id') or 0, item_fk_id=item.pk,
                                          quote__customer_id=line.invoice.customer_id).first()
    return Decimal(str((quote_line.quantity or {}).get('active') or 0)) if quote_line else Decimal('0')


def refuse_hours_twice(line) -> None:
    """Every save of an invoice line: refuse hours that are, or can be, billed by another line.

    ``bare`` is what the line charges above the hours locked to it. It may stay as stored or fall (a
    line is not made unsaveable by what is recorded later); it may rise only while no recorded hours are
    left that it could be. A credit bills no hours."""
    from apps.transactions.models import InvoiceLine
    active = Decimal(str((line.quantity or {}).get('active') or 0))
    if active <= 0:
        return
    item = _hours_item(line)
    if item is None:
        return
    held = _hours(line.time_entries.all()) if line.pk else Decimal('0')
    held += _LOCKING.get().get((item.pk, _source_id(line, 'order_line_id')), Decimal('0'))
    bare = active - held
    if bare <= 0:
        return
    stored = InvoiceLine.objects.filter(pk=line.pk, item_fk_id=item.pk).first() if line.pk else None
    if stored is not None and bare <= Decimal(str((stored.quantity or {}).get('active') or 0)) - held:
        return
    recorded = recorded_elsewhere(line, item, waiting=bare > _quoted(line, item))
    if not recorded:
        return
    from apps.core.services.door import Refused
    billed = sorted({e.invoice_line.invoice.ida or str(e.invoice_line.invoice_id) for e in recorded if e.invoice_line_id})
    unbilled = _hours([e for e in recorded if not e.invoice_line_id])
    where = ' and '.join([*([f'{float(unbilled):g} are waiting to be billed'] if unbilled else []),
                          *([f'{float(_hours(recorded) - unbilled):g} are on {", ".join(billed)}'] if billed else [])])
    name = (line.item or {}).get('description') or item.name or item.ida
    leave = f'Type no more than the {float(held):g} hours locked to this line' if held else \
        'Leave this line at 0 or take it off'
    raise Refused(409, 'hours_recorded', f'{name}: {float(_hours(recorded)):g} hours of this work are recorded, and {where}. '
                  f'A quantity typed here would bill them twice. {leave}, and bill recorded hours by To Invoice on '
                  'their order, or by Add Time on the invoice when they have no order. Work that is not recorded yet '
                  'goes on My Week first.', {'line_id': line.pk})


def copied_hours(line) -> list:
    """The recorded hours behind an invoice line that is being copied: those it bills, and those it could be
    billing. With any, the copy starts at 0 (record_clone): they are the source's to bill."""
    item = _hours_item(line)
    if item is None:
        return []
    return [*line.time_entries.all(), *recorded_elsewhere(line, item)]


def labor_cost(lines) -> Dict[int, Decimal]:
    """{item_id: cost} of our people's time on these invoice lines, at each line's own cost."""
    cost: Dict[int, Decimal] = {}
    for line in lines:
        if is_time(line.item_fk):
            amount = Decimal(str((line.totals or {}).get('cost', 0) or 0)).quantize(Decimal('0.01'))
            cost[line.item_fk_id] = cost.get(line.item_fk_id, Decimal('0')) + amount
    return {k: v for k, v in cost.items() if v}
