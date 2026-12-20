"""What a TimeEntry does at the save door (Bill, 2026-12-14).

A time entry is hours one person worked on one day on one piece of work. It is written when a
time sheet is approved (services/time_sheet.py) or made directly. The door keeps four things
true, and coaches rather than polices everything else:

- it belongs to someone: the person saving it, unless another is named;
- there is one entry per person, day and work;
- its money is the server's: amount = hours x rate when billable, and a rate left blank is
  taken from the order line it draws on;
- once an invoice line has billed it, it is locked.
"""
from __future__ import annotations

from decimal import Decimal

from apps.core.services.behaviours import HookContext, ModelBehaviour, register
from apps.core.services.door import Refused

#: Fields a billed entry may still change: its notes, and the envelopes every record carries.
AFTER_BILLING = frozenset({'notes', 'time_sheet', 'time_sheet_id', 'comments', 'metadata', 'prefs', 'refs', 'dt_modified', 'version'})
#: What says which work the hours are for.
WORK = ('order_line_id', 'project_id', 'action_id', 'item_id')


class TimeEntryBehaviour(ModelBehaviour):
    NEW_REQUIRES = ('dt_begin',)
    NEW_ACCEPTS = ('contact', 'hours', 'purpose', 'time_sheet', 'order_line', 'project_id', 'action_id', 'item',
                   'is_billable', 'notes', 'rate')

    def before_save(self, ctx: HookContext) -> None:
        from apps.transactions.models.time_entry import ACTUAL, BILLED, OPEN, PURPOSES
        obj = ctx.obj
        if ctx.is_update and _was_billed(ctx) and (set(ctx.changed) - AFTER_BILLING):
            raise Refused(409, 'time_billed',
                          'These hours are on an invoice and cannot be changed. Credit the invoice '
                          'line, or enter the difference as a new entry.',
                          {'invoice_line': ctx.was.get('invoice_line_id') or obj.invoice_line_id})
        if not obj.contact_id:
            if ctx.actor.kind in ('user', 'staff') and ctx.actor.user_id:
                obj.contact_id = ctx.actor.user_id
            else:
                raise Refused(400, 'time_needs_person', 'Say whose hours these are: contact.', {})
        obj.purpose = obj.purpose or ACTUAL
        if obj.purpose not in PURPOSES:
            raise Refused(400, 'time_purpose', f"A time entry is hours worked ('actual'), not "
                          f"'{obj.purpose}'. Hours forecast stay on the time sheet.", {'purposes': list(PURPOSES)})
        if not obj.dt_begin:
            raise Refused(400, 'time_needs_day', 'Say which day: dt_begin.', {})
        hours = Decimal(str(obj.hours or 0))
        if hours < 0 or hours > 24:
            raise Refused(400, 'time_hours', 'Hours in one day are between 0 and 24.', {'hours': str(hours)})
        _take_from_line(obj)
        _take_from_action(obj)
        _take_from_item(obj)
        if not ctx.is_update and 'is_billable' not in ctx.data:
            obj.is_billable = _usually_billed(obj)       # a guess; what a person or a sheet says stands
        if not (obj.order_line_id or obj.project_id or obj.action_id or obj.item_id):
            raise Refused(400, 'time_needs_work', 'Say what the hours are for: an order line, a '
                          'project, an action or a time item.', {})
        _one_per_cell(obj)
        rate = Decimal(str(obj.rate or 0))
        obj.amount = (hours * rate).quantize(Decimal('0.01')) if obj.is_billable else Decimal('0')
        obj.status = BILLED if obj.invoice_line_id else OPEN


def _was_billed(ctx: HookContext) -> bool:
    was = ctx.was or {}
    if 'invoice_line_id' in was or 'invoice_line' in was:
        return bool(was.get('invoice_line_id') or was.get('invoice_line'))
    return bool(ctx.obj.invoice_line_id)        # unchanged by this save: what it holds is what it held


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


def _take_from_action(obj) -> None:
    """An entry on an action with no order line takes the action's project and, when the entry
    names no rate, the action's billing rate (action.config.billable, set from a time item)."""
    if not obj.action_id or obj.order_line_id:
        return
    from apps.core.models import Action
    action = Action.objects.filter(pk=obj.action_id).first()
    if action is None:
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
    same = type(obj).objects.filter(contact_id=obj.contact_id, dt_begin=obj.dt_begin,
                                    **{f: getattr(obj, f) for f in WORK})
    if obj.pk:
        same = same.exclude(pk=obj.pk)
    other = same.values_list('pk', flat=True).first()
    if other:
        raise Refused(409, 'time_entry_exists',
                      'There is already an entry for this person, day and work. '
                      f'Change its hours instead of adding another.', {'id': other})


def register_time_entry() -> None:
    register('time_entry', TimeEntryBehaviour())
