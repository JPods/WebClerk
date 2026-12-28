"""What a TimeEntry does at the save door (Bill, 2026-12-21).

One entry is one person's hours, for one destination, from one source. The door keeps these true,
and coaches rather than polices everything else:

- it belongs to someone: the person saving it, unless another is named;
- typed hours are a day (00:01 company time) and a number, one entry per person, day and line of
  the week sheet; clock hours are a period on an action, and the server works out the number;
- its destination is at most one of an order line, an invoice and a customer;
- its money is the server's: amount = hours x rate when billable, and a rate left blank is
  taken from the order line, the action or the time item;
- a change to approved hours, other than to their notes, clears the approval, so they wait alone;
- once an invoice line has billed it, it is locked until that line lets it go.
"""
from __future__ import annotations

import uuid
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Q

from apps.core.services.behaviours import HookContext, ModelBehaviour, register
from apps.core.services.door import Refused

HOUR_MS = 3600000
#: What every record carries, which says nothing about the hours.
HOUSEKEEPING = frozenset({'notes', 'comments', 'metadata', 'prefs', 'refs', 'actions', 'dt_modified', 'dt_last_used',
                          'times_used', 'version', 'health_rating'})
#: What the server itself writes when it approves or bills.
SERVER_MARKS = frozenset({'dt_approved', 'dt_applied', 'invoice_line', 'invoice_line_id', 'status', 'amount'})
DESTINATIONS = ('order_line_id', 'invoice_id', 'customer_id')
#: status: anyone may flag an entry for an admin to delete; flagged hours count nowhere.
FLAGGED = 'delete'


class TimeEntryBehaviour(ModelBehaviour):
    NEW_REQUIRES = ('dt_begin',)
    NEW_ACCEPTS = ('contact', 'hours', 'purpose', 'time_sheet', 'line_key', 'order_line', 'invoice_id', 'customer_id',
                   'project_id', 'action_id', 'item', 'is_billable', 'notes', 'rate')

    def before_save(self, ctx: HookContext) -> None:
        from apps.transactions.models.time_entry import ACTUAL, APPLIED, BILLED, CLOCK, OPEN, PURPOSES
        obj = ctx.obj
        changed = set(ctx.changed) - HOUSEKEEPING
        if ctx.is_update and _was_billed(ctx) and changed and not _is_release(ctx, changed):
            raise Refused(409, 'time_billed',
                          'These hours are on an invoice and cannot be changed. Take them off the invoice '
                          'line, or enter the difference on another line.',
                          {'invoice_line': ctx.was.get('invoice_line_id') or obj.invoice_line_id})
        # The server bills, releases and approves applied hours; it changes nothing else of them either: a
        # clock command writes as the server for the person at the clock (L5-004).
        if ctx.is_update and _was_applied(ctx) and changed and not (ctx.actor.kind == 'system' and changed <= SERVER_MARKS):
            raise Refused(409, 'time_applied',
                          'These hours are applied to their order and are changed there, on the order. '
                          'New hours go on a new line (+).', {'order_line': obj.order_line_id})
        if not ctx.is_update and ctx.actor.kind != 'system':
            _line_not_applied(obj)
        from_line = _from_sheet_line(ctx, changed)
        _belongs_to(ctx)
        obj.purpose = obj.purpose or ACTUAL
        if obj.purpose not in PURPOSES:
            raise Refused(400, 'time_purpose', f"A time entry is hours worked ('actual'), not "
                          f"'{obj.purpose}'. Hours forecast stay on the time sheet.", {'purposes': list(PURPOSES)})
        if not obj.dt_begin:
            raise Refused(400, 'time_needs_day', 'Say which day: dt_begin.', {})
        if obj.source == CLOCK:
            _clock(obj)
        else:
            _typed(obj)
        # What the hours name must exist when it is named; a document deleted since does not stop the
        # hours being approved, noted or moved (L5-003).
        named = None if not ctx.is_update else changed
        _one_destination(obj, named)
        _take_from_line(obj)
        _take_from_action(obj, named)
        _take_from_item(obj)
        if not ctx.is_update and 'is_billable' not in ctx.data and 'is_billable' not in from_line:
            obj.is_billable = _usually_billed(obj)       # a guess; what a person or a sheet says stands
        if not (obj.order_line_id or obj.project_id or obj.action_id or obj.item_id):
            raise Refused(400, 'time_needs_work', 'Say what the hours are for: an order line, a '
                          'project, an action or a time item.', {})
        _one_per_cell(obj)
        if ctx.is_update and obj.dt_approved and 'dt_approved' not in changed and changed - SERVER_MARKS:
            obj.dt_approved = 0
        obj.amount = (Decimal(str(obj.hours)) * Decimal(str(obj.rate or 0))).quantize(Decimal('0.01')) \
            if obj.is_billable and not obj.is_dismissed else Decimal('0')
        # 'delete' is anyone's flag asking an admin to remove it (core 0080); billed hours are never flagged
        obj.status = BILLED if obj.invoice_line_id else APPLIED if obj.dt_applied else \
            (FLAGGED if obj.status == FLAGGED else OPEN)

    def before_delete(self, ctx: HookContext) -> None:
        if ctx.obj.invoice_line_id:
            raise Refused(409, 'time_billed', 'These hours are on an invoice and cannot be deleted. Take them off '
                          'the invoice line first.', {'invoice_line': ctx.obj.invoice_line_id})

    def after_delete(self, ctx: HookContext) -> None:
        """Applied hours an admin deletes are counted out of the order line that held them."""
        if ctx.obj.dt_applied and ctx.obj.order_line_id:
            from apps.transactions.services.time_billing import cover_order_line
            cover_order_line(ctx.obj.order_line_id)


def _was_billed(ctx: HookContext) -> bool:
    was = ctx.was or {}
    if 'invoice_line_id' in was or 'invoice_line' in was:
        return bool(was.get('invoice_line_id') or was.get('invoice_line'))
    return bool(ctx.obj.invoice_line_id)        # unchanged by this save: what it holds is what it held


def _was_applied(ctx: HookContext) -> bool:
    was = ctx.was or {}
    return bool(was.get('dt_applied')) if 'dt_applied' in was else bool(ctx.obj.dt_applied)


def _line_not_applied(obj) -> None:
    """A My Week line whose hours are applied or billed takes no new hours (Bill, 2026-12-23: "Once applied,
    they should be locked to change. Any changes would require a new line")."""
    from apps.transactions.models import TimeEntry
    if not (obj.time_sheet_id and obj.line_key):
        return
    done = TimeEntry.objects.filter(time_sheet_id=obj.time_sheet_id, line_key=obj.line_key).filter(
        Q(dt_applied__gt=0) | Q(invoice_line__isnull=False)).exists()
    if done:
        raise Refused(409, 'time_line_applied', 'This line\'s hours are applied, so the line is locked. '
                      'Add a new line (+) for these hours.', {'line_key': obj.line_key})


def _is_release(ctx: HookContext, changed: set) -> bool:
    """The server taking the hours off their invoice line, and changing nothing else."""
    return ctx.actor.kind == 'system' and not ctx.obj.invoice_line_id and changed <= SERVER_MARKS


def _belongs_to(ctx: HookContext) -> None:
    """Whose hours these are: the person saving them, unless another is named. Anyone who may edit
    time may enter it for another (Bill, 2026-11-28: open by default; approval stays with an admin)."""
    obj = ctx.obj
    if obj.contact_id:
        return
    if ctx.actor.kind not in ('user', 'staff') or not ctx.actor.user_id:
        raise Refused(400, 'time_needs_person', 'Say whose hours these are: contact.', {})
    obj.contact_id = ctx.actor.user_id


def _typed(obj) -> None:
    """A day and a number of hours. The time of day is never asked for or shown (Bill, Q477)."""
    from apps.transactions.services import time_sheet as sheets
    obj.dt_begin = sheets.day_begin(sheets.company_day(obj.dt_begin))
    obj.dt_end = obj.percent_active = None
    obj.line_key = obj.line_key or uuid.uuid4().hex[:12]     # hours made without a sheet are a line of their own
    hours = Decimal(str(obj.hours or 0))
    if hours < 0 or hours > 24:
        raise Refused(400, 'time_hours', 'Hours in one day are between 0 and 24.', {'hours': str(hours)})
    obj.hours = hours


def _clock(obj) -> None:
    """A period on an action. The server works out the hours; while it runs they are 0."""
    if not obj.action_id:
        raise Refused(400, 'clock_needs_action', 'A clock runs on an action: action_id.', {})
    obj.line_key = ''
    if obj.percent_active is None:
        obj.percent_active = 100
    if not 0 <= obj.percent_active <= 100:
        raise Refused(400, 'clock_share', 'Percent active is between 0 and 100.', {'percent_active': obj.percent_active})
    if obj.dt_end is not None and obj.dt_end < obj.dt_begin:
        raise Refused(400, 'clock_order', 'The stop is before the start.', {'dt_begin': obj.dt_begin, 'dt_end': obj.dt_end})
    obj.hours = clock_hours(obj.dt_begin, obj.dt_end, obj.percent_active)


def clock_hours(dt_begin, dt_end, percent_active) -> Decimal:
    """(end - begin) x percent_active when the company counts it (company profile
    ``time.percent_active``), else the whole period. Rounding waits until the hours are billed."""
    if not dt_end:
        return Decimal('0')
    hours = Decimal(dt_end - dt_begin) / HOUR_MS
    if time_rules()['percent_active']:
        hours = hours * Decimal(percent_active) / 100
    return hours.quantize(Decimal('0.01'))


#: What the company profile's ``time`` section holds when it says nothing (Bill, 2026-12-17, Q249).
RULES = {'round_minutes': 15, 'percent_active': True}


def time_rules() -> dict:
    from apps.core.services.company_profile import company_config
    return {**RULES, **{k: v for k, v in company_config('time').items() if k in RULES}}


def billed_hours(entry) -> Decimal:
    """The hours an invoice takes from an entry: typed hours as typed; clock hours rounded to the
    company's ``time.round_minutes``, never less than one step (0 keeps them to the hundredth)."""
    from apps.transactions.models.time_entry import CLOCK
    hours = Decimal(str(entry.hours or 0))
    if entry.source != CLOCK or hours <= 0:
        return hours
    minutes = time_rules()['round_minutes']
    try:
        step = Decimal(str(minutes or 0)) / 60
    except Exception:
        raise Refused(400, 'company_time_rounding', f'Company profile time.round_minutes "{minutes}" is not a '
                      'number of minutes (15 for a quarter hour).', {})
    if step <= 0:
        return hours
    return max(step, (hours / step).quantize(Decimal('1'), rounding=ROUND_HALF_UP) * step).quantize(Decimal('0.01'))


def _from_sheet_line(ctx: HookContext, changed: set) -> set:
    """Hours typed on a My Week line are that line's: what the save does not say (the work, where they
    go, whether they are billed) comes from the line, so a day that began as a note goes where the line
    goes. A day that has no destination takes the line's when its hours are typed (L5-002). The fields taken."""
    from apps.transactions.models import TimeSheet
    from apps.transactions.services.time_sheet import ON_ENTRY
    obj = ctx.obj
    if not (obj.time_sheet_id and obj.line_key) or (ctx.is_update and (ctx.actor.kind == 'system' or 'hours' not in changed)):
        return set()
    config = TimeSheet.objects.filter(pk=obj.time_sheet_id).values_list('config', flat=True).first() or {}
    line = next((l for l in config.get('lines') or [] if isinstance(l, dict) and l.get('key') == obj.line_key), None)
    if line is None:
        return set()
    taken = set()
    said = {k[:-3] if k.endswith('_id') else k for k in ctx.data}
    goes = {'order_line', 'invoice', 'customer'}
    placed = bool(said & goes) or any(getattr(obj, f) for f in DESTINATIONS)
    for field in ON_ENTRY:
        name = field[:-3] if field.endswith('_id') else field
        value = line.get(field)
        if value is None or name in said or (placed if name in goes else ctx.is_update):
            continue
        setattr(obj, 'order_line_id' if field == 'order_line' else field, value)
        taken.add(field)
    return taken


def _one_destination(obj, named=None) -> None:
    check_destination({f: getattr(obj, f) for f in DESTINATIONS},
                      exists=named is None or bool(named & {*DESTINATIONS, 'order_line'}))


def check_destination(values: dict, exists: bool = True) -> None:
    """Hours go to at most one of an order line, an invoice and a customer, and that one exists
    (``exists`` False: it was named before this save, and may have been deleted since)."""
    named = [f for f in DESTINATIONS if values.get(f)]
    if len(named) > 1:
        raise Refused(400, 'time_one_destination', 'Hours go to one place: an order line, an invoice or a customer. '
                      'Put the rest on another line.', {'named': named})
    if not named or not exists:
        return
    from apps.orgs.models import OrgBase
    from apps.transactions.models import Invoice, OrderLine
    model, what = {'order_line_id': (OrderLine, 'order line'), 'invoice_id': (Invoice, 'invoice'),
                   'customer_id': (OrgBase, 'customer')}[named[0]]
    pk = values[named[0]]
    if not model.objects.filter(pk=pk).exists():
        raise Refused(400, 'time_destination_not_found', f'There is no {what} {pk}.', {named[0]: pk})


def _take_from_line(obj) -> None:
    """An entry on an order line takes what the line knows: its project, and its rate when the
    entry names none (a guess the person may type over)."""
    line = obj.order_line
    if line is None:
        return
    if not obj.project_id:
        links = ((line.order.refs or {}).get('links') or {}).get('project') or []
        first = links[0] if links else None
        obj.project_id = (first.get('id') if isinstance(first, dict) else first) or None
    if not obj.rate:
        obj.rate = Decimal(str((line.price or {}).get('unit') or 0)).quantize(Decimal('0.01'))


def _take_from_action(obj, named=None) -> None:
    """An entry on an action with no order line takes the action's project and, when the entry
    names no rate, the action's billing rate (action.config.billable, set from a time item)."""
    if not obj.action_id or obj.order_line_id:
        return
    from apps.core.models import Action
    action = Action.objects.filter(pk=obj.action_id).first()
    if action is None:
        if named is not None and 'action_id' not in named:
            return                                   # deleted since these hours were entered
        raise Refused(400, 'time_action_not_found', f'There is no action {obj.action_id}.', {'action_id': obj.action_id})
    if not obj.project_id and action.project_id:
        obj.project_id = action.project_id
    billable = (action.config or {}).get('billable') if isinstance(action.config, dict) else None
    if not obj.rate and isinstance(billable, dict) and billable.get('rate'):
        obj.rate = Decimal(str(billable['rate'])).quantize(Decimal('0.01'))


def _take_from_item(obj) -> None:
    """An entry on a time item takes its list price as the rate when neither the entry nor its
    order line names one. The invoice prices the customer's own rate; this one is the estimate."""
    item = obj.item
    if item is None or obj.rate:
        return
    price = item.price if isinstance(item.price, dict) else {}
    obj.rate = Decimal(str(price.get('base') or 0)).quantize(Decimal('0.01'))


def _usually_billed(obj) -> bool:
    from apps.transactions.services.time_sheet import billable_guess
    if obj.action_id and not obj.order_line_id:
        from apps.core.models import Action
        config = Action.objects.filter(pk=obj.action_id).values_list('config', flat=True).first()
        bill = config.get('billable') if isinstance(config, dict) else None
        if isinstance(bill, dict) and bill.get('is_billable') is False:
            return False
    return billable_guess(obj.item)


def _one_per_cell(obj) -> None:
    from apps.transactions.models.time_entry import CLOCK
    cell = {'action_id': obj.action_id} if obj.source == CLOCK else {'line_key': obj.line_key}
    other = (type(obj).objects.filter(contact_id=obj.contact_id, dt_begin=obj.dt_begin, source=obj.source, **cell)
             .exclude(pk=obj.pk).values_list('pk', flat=True).first())
    if other:
        raise Refused(409, 'time_entry_exists', 'There is already an entry for this person, day and line. '
                      'Change its hours instead of adding another.', {'id': other})


def register_time_entry() -> None:
    register('time_entry', TimeEntryBehaviour())
