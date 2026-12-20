"""Approved hours become an order's invoice, and are marked billed (Bill, 2026-12-17: "that is the
purpose. It bills and accounts for costs").

order~to_invoice asks ``fill`` how much of each line of hours to bill: its approved, billable
hours no invoice holds yet, oldest first, up to what the order has left. When the invoice is
saved ``mark`` names its line on those entries, which locks them (status billed). Deleting the
invoice line opens them again (``reopen``, from signals.py).

Hours on no order go straight on an invoice (Bill, 2026-12-19, Q395: "Some business will not
need to track partial shipments. They will invoice directly without an order"):
``invoice~time_waiting`` lists them and ``invoice~add_time`` adds the chosen ones as lines.

On either path hours are billed only while the sheet that holds them is approved: a sheet changed
since is open again, and its entries may not match it.

A line of hours is a service sold by the hour. One nobody has put on a time sheet is sold
without tracking and goes whole, as any other line does. The person may change the quantity on
the saved invoice: that is what the customer is charged, and the hours stay billed by it.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, List, Tuple

HOURS = ('HR', 'HRS', 'HOUR', 'HOURS')
TIME_TRACKING = 'time-tracking'


def sells_hours(item) -> bool:
    """A service sold by the hour."""
    return item is not None and item.kind == item.KIND_SERVICE and str(item.uom or '').upper() in HOURS


def is_time(item) -> bool:
    """Work by our own people: hours, or a time item in another unit (a day, a flat visit)."""
    return sells_hours(item) or (item is not None and item.purpose == TIME_TRACKING)


def _ready():
    """Entries an invoice may bill: billable, on no invoice, and on no sheet that is open again."""
    from django.db.models import Q
    from apps.transactions.models import TimeEntry
    from apps.transactions.models.time_sheet import APPROVED
    return (TimeEntry.objects.filter(is_billable=True, invoice_line__isnull=True, hours__gt=0)
            .filter(Q(time_sheet__isnull=True) | Q(time_sheet__status=APPROVED)).order_by('dt_begin', 'id'))


def _unbilled(order_line_id: int):
    return _ready().filter(order_line_id=order_line_id).select_for_update(of=('self',))


def _that_fit(order_line_id: int, most) -> Tuple[list, Decimal, Decimal]:
    """(entries, their hours, the hours left out): the oldest whole entries within ``most``."""
    most, entries, total = Decimal(str(most)), list(_unbilled(order_line_id)), Decimal('0')
    taken = []
    for entry in entries:
        if total + entry.hours > most:
            break
        taken.append(entry)
        total += entry.hours
    return taken, total, sum((e.hours for e in entries), Decimal('0')) - total


def _waiting(order_line_id: int) -> Decimal:
    """Hours on this order line on sheets nobody has approved yet."""
    from apps.transactions.models import TimeSheet
    from apps.transactions.models.time_sheet import OPEN
    total = Decimal('0')
    for sheet in TimeSheet.objects.filter(status=OPEN, config__lines__contains=[{'order_line': order_line_id}]):
        for line in sheet.config.get('lines') or []:
            if line.get('order_line') == order_line_id:
                total += sum((Decimal(str(h or 0)) for h in line.get('hours') or []), Decimal('0'))
    return total


def fill(lines: List[dict]) -> Tuple[List[dict], List[str]]:
    """Each built invoice line of hours at its approved, unbilled hours (0 when there are none),
    and what the person should know. Every other line is returned as it came."""
    from apps.transactions.models import OrderLine, TimeEntry
    ids = [((l.get('refs') or {}).get('source') or {}).get('order_line_id') for l in lines]
    held = {l.pk: l for l in OrderLine.objects.select_related('item_fk').filter(pk__in=[i for i in ids if i])}
    notes = []
    for line, order_line_id in zip(lines, ids):
        source = held.get(order_line_id)
        quantity = line.get('quantity') or {}
        left = float(quantity.get('active') or 0)
        if source is None or left <= 0 or not sells_hours(source.item_fk):
            continue
        name = (source.item or {}).get('description') or source.item_fk.name or source.item_fk.ida
        waiting = _waiting(order_line_id)
        if not waiting and not TimeEntry.objects.filter(order_line_id=order_line_id).exists():
            notes.append(f'{name}: no time is recorded on this line, so all {left:g} hours left were invoiced. '
                         'Change the quantity if that is not what was worked.')
            continue
        _entries, hours, over = _that_fit(order_line_id, left)
        line['quantity'] = {**quantity, 'active': float(hours), 'staged': float(hours)}
        said = f'{name}: {float(hours):g} approved hours invoiced' if hours else f'{name}: no approved hours to invoice'
        if over:
            said += (f'; {float(over):g} approved hours are beyond the {left:g} left on the order. '
                     'Raise the order line to bill them')
        if waiting:
            said += f'; {float(waiting):g} hours are on sheets not approved yet'
        notes.append(said + '.')
    return lines, notes


def mark(invoice) -> int:
    """Name each invoice line on the approved hours it bills, which locks them."""
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    count = 0
    for line in invoice.lines.select_related('item_fk').all():
        source_id = ((line.refs or {}).get('source') or {}).get('order_line_id')
        if not source_id or not sells_hours(line.item_fk):
            continue
        entries, _hours, _over = _that_fit(int(source_id), (line.quantity or {}).get('active') or 0)
        for entry in entries:
            # the server's own act: the one who invoices need not be one who may edit time
            save_record(Actor.system(source='command'), {'model_name': 'time_entry', 'id': entry.pk},
                        server_set={'invoice_line_id': line.pk})
            count += 1
    return count


def time_waiting(ctx) -> Dict[str, Any]:
    """Approved, billable hours that are on no order and no invoice, for this invoice to take.
    A read: writes nothing."""
    from apps.core.models import Action
    from apps.transactions.models import Project
    entries = list(_ready().filter(order_line__isnull=True).select_related('contact', 'item'))
    projects = dict(Project.objects.filter(pk__in={e.project_id for e in entries if e.project_id}).values_list('pk', 'name'))
    from apps.core.services.action_clock import action_name
    actions = {a.pk: action_name(a) for a in Action.objects.filter(pk__in={e.action_id for e in entries if e.action_id})}
    return {'id': ctx.obj.pk, 'entries': [
        {'id': e.pk, 'dt_begin': e.dt_begin, 'hours': float(e.hours), 'rate': float(e.rate), 'amount': float(e.amount),
         'notes': e.notes, 'contact_id': e.contact_id, 'person': e.contact.attention or e.contact.email,
         'project_id': e.project_id, 'project': projects.get(e.project_id, ''),
         'action_id': e.action_id, 'action': actions.get(e.action_id, ''),
         'item_id': e.item_id, 'item': (e.item.name or e.item.ida) if e.item else ''} for e in entries]}


def add_time(ctx) -> Dict[str, Any]:
    """Put approved hours that are on no order straight on this invoice, and lock them.

    {entries: [time_entry ids], item?: id}. One line for each time item, at this customer's price
    for it; ``item`` says what hours recorded with no item are sold as.
    """
    from apps.core.services.door import Actor, Refused
    from apps.core.services.save import save_record
    from apps.products.models import Item
    from apps.products.services.price_resolver import flag_below_margin, resolve_price
    from apps.transactions.models import TimeEntry
    from apps.transactions.models.time_sheet import APPROVED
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
    entries = list(TimeEntry.objects.select_for_update(of=('self',)).select_related('time_sheet')
                   .filter(pk__in=ids).order_by('dt_begin', 'id'))
    if len(entries) != len(ids):
        raise Refused(404, 'time_entry_not_found', 'Some of those hours are no longer there. Read the list again.',
                      {'entries': [{'id': i} for i in sorted(set(ids) - {e.pk for e in entries})]})

    def refuse(which, status, code, message):
        if which:
            raise Refused(status, code, message, {'entries': [{'id': e.pk} for e in which]})
    refuse([e for e in entries if e.invoice_line_id], 409, 'time_already_billed',
           'Some of those hours are already on an invoice. Read the list again.')
    refuse([e for e in entries if e.order_line_id], 409, 'time_on_an_order',
           'Some of those hours are on an order. Invoice them from the order, so that what is left on it stays right.')
    refuse([e for e in entries if e.time_sheet_id and e.time_sheet.status != APPROVED], 409, 'time_not_approved',
           'Some of those hours are on a week sheet that is open. Approve it on My Week first.')
    refuse([e for e in entries if not e.is_billable or e.hours <= 0], 409, 'time_not_billable',
           'Some of those hours are marked not billable. Mark their row billable on My Week, and approve it.')
    refuse([e for e in entries if not (e.item_id or other)], 400, 'time_needs_item',
           'Some of those hours name no time item. Say what they are sold as: item.')

    by_item: Dict[int, list] = {}
    for entry in entries:
        by_item.setdefault(entry.item_id or other, []).append(entry)
    items = {i.pk: i for i in Item.objects.filter(pk__in=by_item)}
    if set(by_item) - set(items):
        raise Refused(400, 'time_item_not_found', f'There is no item {sorted(set(by_item) - set(items))[0]}.', {})
    lines, quotes = [], []
    for item_id, group in by_item.items():
        item, hours = items[item_id], sum((e.hours for e in group), Decimal('0'))
        if not sells_hours(item):
            raise Refused(400, 'time_item_not_hours', f'{item.name or item.ida} is not sold by the hour. '
                          'Choose an item whose unit is HR.', {'item': {'id': item_id}})
        quote = resolve_price(item, customer_id=invoice.customer_id, qty=hours, level=invoice.price_level)
        quotes.append((item_id, quote))
        lines.append({'_dirty': True, 'item_fk_id': item_id,
                      'item': {'id': item_id, 'item_id': item_id, 'ida_item': item.ida, 'description': item.name or item.ida},
                      'quantity': {'active': float(hours)}, 'price': {'unit': float(quote.price)},
                      'cost': {'unit': float(quote.unit_cost or 0)}})
    before = set(invoice.lines.values_list('pk', flat=True))
    result = save_record(ctx.actor, {'model_name': 'invoice', 'id': invoice.pk, 'lines': lines})
    made = {line.item_fk_id: line.pk for line in result.obj.lines.exclude(pk__in=before)}
    for item_id, group in by_item.items():
        for entry in group:
            save_record(Actor.system(source='command'), {'model_name': 'time_entry', 'id': entry.pk},
                        server_set={'invoice_line_id': made[item_id]})
    for item_id, quote in quotes:
        flag_below_margin(item_id, quote, invoice.customer_id)
    hours = float(sum((e.hours for e in entries), Decimal('0')))
    return {'id': invoice.pk, 'lines': sorted(made.values()), 'entries': len(entries), 'hours': hours,
            'messages': list(result.messages or []),
            'process_note': f'invoice~add_time: {hours:g} approved hours on {len(made)} line(s)'}


def register_time_billing() -> None:
    from apps.core.services.verbs import register_command
    register_command('invoice', 'time_waiting', time_waiting)
    register_command('invoice', 'add_time', add_time)


def reopen(invoice_line_id: int) -> None:
    """The invoice line is being deleted: the hours it billed are open to bill again. Written
    directly, since the door refuses a change to a billed entry."""
    from django.db.models import F
    from apps.transactions.models import TimeEntry
    from apps.transactions.models.time_entry import OPEN
    TimeEntry.objects.filter(invoice_line_id=invoice_line_id).update(
        invoice_line=None, status=OPEN, version=F('version') + 1)


def labor_cost(lines) -> Dict[int, Decimal]:
    """{item_id: cost} of our people's time on these invoice lines, at each line's own cost."""
    cost: Dict[int, Decimal] = {}
    for line in lines:
        if is_time(line.item_fk):
            amount = Decimal(str((line.totals or {}).get('cost', 0) or 0)).quantize(Decimal('0.01'))
            cost[line.item_fk_id] = cost.get(line.item_fk_id, Decimal('0')) + amount
    return {k: v for k, v in cost.items() if v}
