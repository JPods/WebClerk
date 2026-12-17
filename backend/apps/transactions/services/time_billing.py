"""Approved hours become an order's invoice, and are marked billed (Bill, 2026-12-17: "that is the
purpose. It bills and accounts for costs").

order~to_invoice asks ``fill`` how much of each line of hours to bill: its approved, billable
hours no invoice holds yet, oldest first, up to what the order has left. When the invoice is
saved ``mark`` names its line on those entries, which locks them (status billed). Deleting the
invoice line opens them again (``reopen``, from signals.py).

A line of hours is a service sold by the hour. One nobody has put on a time sheet is sold
without tracking and goes whole, as any other line does. The person may change the quantity on
the saved invoice: that is what the customer is charged, and the hours stay billed by it.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Dict, List, Tuple

HOURS = ('HR', 'HRS', 'HOUR', 'HOURS')
TIME_TRACKING = 'time-tracking'


def sells_hours(item) -> bool:
    """A service sold by the hour."""
    return item is not None and item.kind == item.KIND_SERVICE and str(item.uom or '').upper() in HOURS


def is_time(item) -> bool:
    """Work by our own people: hours, or a time item in another unit (a day, a flat visit)."""
    return sells_hours(item) or (item is not None and item.purpose == TIME_TRACKING)


def _unbilled(order_line_id: int):
    from apps.transactions.models import TimeEntry
    return (TimeEntry.objects.select_for_update().filter(
        order_line_id=order_line_id, is_billable=True, invoice_line__isnull=True, hours__gt=0)
        .order_by('dt_begin', 'id'))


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
