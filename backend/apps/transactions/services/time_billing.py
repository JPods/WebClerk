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
its entries are let go through the door (``release``) and are ready to bill again.
"""
from __future__ import annotations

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
    """(entries, their hours): every ready entry on this order line, oldest first (Q505: no cap)."""
    entries = list(_ready().filter(order_line_id=order_line_id).select_for_update(of=('self',)))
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
        notes.append(said + '.' + _both_said(entries))
    return lines, notes, chosen, raised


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
    result = save_record(ctx.actor, {'model_name': 'invoice', 'id': invoice.pk, 'lines': lines})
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
    left as it was: approving is an admin's, and separate. The line's quantity is not changed: the
    person sets what the customer is charged, and the week shows the difference."""
    from apps.core.services.door import Refused
    from apps.core.services.role_filter import get_user_filter_config
    from apps.transactions.models import TimeEntry
    invoice, data = ctx.obj, ctx.data or {}
    if ctx.actor.is_guarded and not (get_user_filter_config(ctx.actor, 'time_entry') or {}).get('edit'):
        raise Refused(403, 'apply_needs_time_edit', 'Hours are applied by someone whose role may edit time entries.', {})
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


def time_line(ctx) -> Dict[str, Any]:
    """The order line that hours of this item go to on this order (Q529, Bill 2026-12-23: "add sum into
    an existing line for that item if one exists ... or if a line does not exist for that item, create
    it"; "It should never name a line from another so or inv").

    {item: id}. A person names only the order on My Week; the line is the order's first line of that
    item. With none, a line of the item is added at quantity 0 and this customer's price, with a process
    note, marked metadata.time_line: its quantity follows the hours sent to it (cover_order_line)."""
    from apps.core.services.comment_stamp import append_comment
    from apps.core.services.door import Actor, Refused
    from apps.core.services.save import save_record
    from apps.products.models import Item
    from apps.products.services.price_resolver import resolve_price
    from apps.transactions.models import OrderLine
    order, data = ctx.obj, ctx.data or {}
    try:
        item = Item.objects.get(pk=int(data.get('item') or 0))
    except (TypeError, ValueError, Item.DoesNotExist):
        raise Refused(400, 'time_line_needs_item', 'Say which time item the hours are: item.', {})
    if not sells_hours(item):
        raise Refused(400, 'time_item_not_hours', f'{item.name or item.ida} is not sold by the hour, so its time '
                      'is not billed on an order. Send it to an invoice or the customer.', {'item': {'id': item.pk}})
    line = OrderLine.objects.filter(order_id=order.pk, item_fk_id=item.pk).order_by('line_number', 'pk').first()
    if line is not None:
        return {'id': order.pk, 'order_line': line.pk, 'line_number': line.line_number, 'created': False}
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
    user = getattr(ctx.actor, 'user', None)
    who = (getattr(user, 'attention', '') or getattr(user, 'email', '') or 'someone') if user else 'the system'
    append_comment(line, 'process', f'Line added for {item.name or item.ida} hours sent to {order.ida} on My Week '
                   f'by {who}; To Invoice bills the approved hours into it (Q529).',
                   source='time_billing', key=f'time-line-{line.pk}', data={'item_id': item.pk})
    # metadata.time_line: this line exists for hours, so its quantity follows them (cover_order_line).
    OrderLine.objects.filter(pk=line.pk).update(comments=line.comments,
                                                metadata={**(line.metadata or {}), 'time_line': True})
    cover_order_line(line.pk)
    return {'id': order.pk, 'order_line': line.pk, 'line_number': line.line_number, 'created': True,
            'process_note': f'order~time_line: line {line.line_number} added for {item.ida}'}


def cover_order_line(order_line_id: int) -> Optional[Tuple[float, float]]:
    """A line added for hours (time_line) holds the hours sent to it (Q529, Bill: "add sum into an existing
    line for that item"; "the hours did not transfer"): its quantity follows them as they are typed or
    clocked, up or down, never below what is already invoiced, with a process note. Billable hours,
    approved or not. A line with an ordered quantity of its own is raised at To Invoice instead (Q505;
    Q531 asks Bill). A journalized order is left as it is. (was, now), or None."""
    from django.db.models import Sum
    from apps.core.services.comment_stamp import append_comment
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    from apps.transactions.models import InvoiceLine, OrderLine, TimeEntry
    line = OrderLine.objects.select_related('order').filter(pk=order_line_id).first()
    if line is None or not (line.metadata or {}).get('time_line') or line.order.dt_journaled:
        return None
    hours = (TimeEntry.objects.filter(order_line_id=order_line_id, is_billable=True, is_dismissed=False, hours__gt=0)
             .exclude(status='delete').aggregate(h=Sum('hours'))['h']) or Decimal('0')
    invoiced = sum((Decimal(str((l.quantity or {}).get('active') or 0)) for l in
                    InvoiceLine.objects.filter(refs__source__order_line_id=order_line_id)), Decimal('0'))
    now = max(hours, invoiced)
    was = Decimal(str((line.quantity or {}).get('active') or 0))
    if now == was:
        return None
    save_record(Actor.system(source='command'), {'model_name': 'order', 'id': line.order_id, 'lines': [
        {'_dirty': True, 'id': line.pk, 'quantity': {'active': float(now)}}]})
    line.refresh_from_db()
    append_comment(line, 'process', f'Quantity {float(was):g} → {float(now):g}: the hours sent to this line on My Week '
                   f'(Q529).', source='time_billing', key=f'hours-{line.pk}-{float(was):g}-{float(now):g}',
                   data={'from': float(was), 'to': float(now)})
    OrderLine.objects.filter(pk=line.pk).update(comments=line.comments)
    return float(was), float(now)


def hours_lines(order_id: int) -> set:
    """Order lines of this order that sell hours and hold approved, unbilled hours: To Invoice takes them
    even with nothing left to ship (a line added for hours starts at 0; Q529)."""
    from apps.transactions.models import OrderLine
    ready = set(_ready().filter(order_line__order_id=order_id).values_list('order_line_id', flat=True))
    return {l.pk for l in OrderLine.objects.select_related('item_fk').filter(pk__in=ready) if sells_hours(l.item_fk)}


def register_time_billing() -> None:
    from apps.core.services.verbs import register_command
    register_command('order', 'time_line', time_line, admit=_may_edit_time)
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
