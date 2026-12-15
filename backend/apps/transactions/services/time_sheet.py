"""The time sheet at the save door, and its approval (Bill, 2026-12-14).

A person's week is one TimeSheet whose ``config.lines`` hold the hours as arrays. The door
keeps the sheet well formed and coaches; it refuses only what would damage the books. Approval
(``time_sheet~approve``) writes one TimeEntry per day and line with hours worked, and those
entries are what an order and an invoice draw on.

Days. A beginning is 00:01 in the company's time (company profile ``regional.timezone``),
stored as UTC epoch ms and shown in the reader's local time (Bill, 2026-12-14). A sheet's
``dt_begin`` is 00:01 on its Monday; day ``i`` of a line is 00:01 on Monday + i days.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from apps.core.services.behaviours import HookContext, ModelBehaviour, register
from apps.core.services.door import Refused

DAYS = 7
WORK = ('order_line', 'project_id', 'action_id', 'item_id')
#: The purpose of every time item. One with no price is administrative time (holiday, PTO,
#: training): recorded, costed, never billed.
TIME_TRACKING = 'time-tracking'


def company_zone():
    """The company's time zone; UTC when the profile names none."""
    from apps.core.services.company_profile import company_config
    name = company_config('regional').get('timezone')
    try:
        return ZoneInfo(name) if name else timezone.utc
    except Exception:
        raise Refused(400, 'company_timezone',
                      f'Company profile regional.timezone "{name}" is not a time zone '
                      f'(for example America/New_York).', {'timezone': name})


def day_begin(day: date) -> int:
    """00:01 of a calendar day in the company's time, as UTC epoch ms."""
    return int(datetime(day.year, day.month, day.day, 0, 1, tzinfo=company_zone()).timestamp() * 1000)


def company_day(ms: int) -> date:
    """The company's calendar day a moment falls on."""
    return datetime.fromtimestamp(int(ms) / 1000, tz=company_zone()).date()


def week_begin(ms: int) -> int:
    """00:01 on the Monday of the company week a moment falls in."""
    day = company_day(ms)
    return day_begin(day - timedelta(days=day.weekday()))


def work_key(order_line, project_id, action_id, item=None) -> tuple:
    """What identifies a piece of work. An order line stands for itself, and so does an action:
    an entry on one also carries its project, which the sheet's line need not name. An item is
    the kind of time (PTO, training, a billing rate), alone or on a project."""
    return (order_line or None, None if (order_line or action_id) else (project_id or None),
            action_id or None, item or None)


def line_key(line: dict) -> tuple:
    return work_key(*(line.get(k) for k in WORK))


def _hours(value, where: str) -> Optional[float]:
    if value in (None, ''):
        return None
    try:
        number = round(float(value), 2)
    except (TypeError, ValueError):
        raise Refused(400, 'sheet_hours', f'{where}: "{value}" is not a number of hours.', {'value': value})
    if number < 0 or number > 24:
        raise Refused(400, 'sheet_hours', f'{where}: hours in one day are between 0 and 24.', {'value': value})
    return number


def _week(values, where: str, blank) -> list:
    values = list(values) if isinstance(values, (list, tuple)) else []
    if len(values) > DAYS:
        raise Refused(400, 'sheet_week', f'{where}: a week has seven days, Monday to Sunday.', {'given': len(values)})
    return values + [blank] * (DAYS - len(values))


def tidy_lines(lines) -> List[dict]:
    """The sheet's lines, each with its work named once and seven positions of each array."""
    out, seen = [], set()
    for n, line in enumerate(lines or [], start=1):
        if not isinstance(line, dict):
            raise Refused(400, 'sheet_line', f'Line {n} is not a line of the sheet.', {'line': n})
        work = {k: (int(line[k]) if line.get(k) else None) for k in WORK}
        if not any(work.values()):
            raise Refused(400, 'sheet_needs_work', f'Line {n}: say what the hours are for: an order '
                          f'line, a project, an action or a time item.', {'line': n})
        key = work_key(*work.values())
        if key in seen:
            raise Refused(409, 'sheet_line_twice', f'Line {n} is the same work as a line above it. '
                          f'Put the hours on that line.', {'line': n})
        seen.add(key)
        out.append({**work, 'is_billable': bool(line.get('is_billable', True)),
                    'hours': [_hours(v, f'Line {n}') for v in _week(line.get('hours'), f'Line {n}', None)],
                    'planned': [_hours(v, f'Line {n}') for v in _week(line.get('planned'), f'Line {n}', None)],
                    'notes': [str(v or '') for v in _week(line.get('notes'), f'Line {n}', '')]})
    unpriced = _unpriced_items(line['item_id'] for line in out)
    for line in out:
        if line['item_id'] in unpriced:
            line['is_billable'] = False            # holiday, PTO, training: never billed
    return out


def unpriced(item) -> bool:
    """True for a time item with no price: administrative time."""
    price = item.price if isinstance(item.price, dict) else {}
    return not float(price.get('base') or 0)


def _unpriced_items(ids) -> set:
    ids = {i for i in ids if i}
    if not ids:
        return set()
    from apps.products.models import Item
    found = {item.pk: item for item in Item.objects.filter(pk__in=ids)}
    missing = ids - set(found)
    if missing:
        raise Refused(400, 'sheet_item_not_found', f'There is no item {sorted(missing)[0]}.', {'items': sorted(missing)})
    return {pk for pk, item in found.items() if unpriced(item)}


class TimeSheetBehaviour(ModelBehaviour):
    NEW_REQUIRES = ('dt_begin',)
    NEW_ACCEPTS = ('contact', 'config')

    def before_save(self, ctx: HookContext) -> None:
        from apps.transactions.models.time_sheet import APPROVED, OPEN
        obj = ctx.obj
        if not obj.contact_id:
            if ctx.actor.kind in ('user', 'staff') and ctx.actor.user_id:
                obj.contact_id = ctx.actor.user_id
            else:
                raise Refused(400, 'sheet_needs_person', 'Say whose week this is: contact.', {})
        if not obj.dt_begin:
            raise Refused(400, 'sheet_needs_week', 'Say which week: dt_begin, any moment in it.', {})
        obj.dt_begin = week_begin(obj.dt_begin)
        other = (type(obj).objects.filter(contact_id=obj.contact_id, dt_begin=obj.dt_begin)
                 .exclude(pk=obj.pk).values_list('pk', flat=True).first())
        if other:
            raise Refused(409, 'sheet_exists', 'This person already has a time sheet for that week. '
                          'Open it and add the hours there.', {'id': other})
        config = dict(obj.config) if isinstance(obj.config, dict) else {}
        was_lines = ((ctx.was or {}).get('config') or {}).get('lines') if ctx.is_update else None
        if not ctx.is_update and not config.get('lines'):
            config['lines'] = _carried_lines(obj)          # last week's rows: a guess beats a blank
        config['lines'] = tidy_lines(config.get('lines'))
        if getattr(ctx, 'verb', '') != 'approve':
            # A sheet changed after approval is open again: its entries no longer match it.
            changed = ctx.is_update and was_lines is not None and tidy_lines(was_lines) != config['lines']
            if not ctx.is_update or changed or obj.status not in (OPEN, APPROVED):
                obj.status = OPEN
        obj.config = config


def _carried_lines(obj) -> List[dict]:
    last = (type(obj).objects.filter(contact_id=obj.contact_id, dt_begin__lt=obj.dt_begin)
            .order_by('-dt_begin').first())
    return [{k: line.get(k) for k in WORK + ('is_billable',)}
            for line in ((last.config or {}).get('lines') or [])] if last else []


def approve(ctx) -> Dict[str, Any]:
    """Write the sheet's hours worked as time entries, and bring earlier entries into line.

    One entry per line and day with hours. An entry the sheet no longer has is removed; one
    whose hours changed is changed; hours an invoice has billed are left, and a sheet that
    disagrees with them is refused with the cells named.
    """
    from apps.core.services import access
    from apps.core.services.delete import delete_record
    from apps.core.services.save import save_record
    from apps.transactions.models import TimeEntry
    from apps.transactions.models.time_sheet import APPROVED
    sheet, actor = ctx.obj, ctx.actor
    if not access.is_admin(actor):
        raise Refused(403, 'approve_needs_admin', 'A time sheet is approved by an admin.', {})
    lines = tidy_lines((sheet.config or {}).get('lines'))
    monday = company_day(sheet.dt_begin)
    wanted: Dict[tuple, dict] = {}
    for line in lines:
        for i, hours in enumerate(line['hours']):
            if hours:
                dt = day_begin(monday + timedelta(days=i))
                wanted[(dt,) + line_key(line)] = {
                    'dt_begin': dt, 'hours': hours, 'notes': line['notes'][i],
                    'is_billable': line['is_billable'], 'item': line['item_id'],
                    **{k: line[k] for k in WORK if k != 'item_id'}}
    existing = {(e.dt_begin,) + work_key(e.order_line_id, e.project_id, e.action_id, e.item_id): e
                for e in TimeEntry.objects.filter(time_sheet=sheet)}
    billed_changed = [
        {'dt_begin': key[0], 'entry': e.pk, 'billed_hours': str(e.hours),
         'sheet_hours': (wanted.get(key) or {}).get('hours', 0)}
        for key, e in existing.items()
        if e.invoice_line_id and Decimal(str((wanted.get(key) or {}).get('hours', 0))) != e.hours]
    if billed_changed:
        raise Refused(409, 'sheet_changes_billed_hours',
                      f'{len(billed_changed)} day(s) on this sheet differ from hours already on an '
                      f'invoice. Put those days back, or credit the invoice line first.',
                      {'days': billed_changed})
    made = changed = removed = 0
    for key, e in existing.items():
        if key not in wanted:
            delete_record(actor, 'time_entry', e.pk, visible_only=False); removed += 1
    for key, values in wanted.items():
        e = existing.get(key)
        if e is None:
            save_record(actor, {'model_name': 'time_entry', 'contact': sheet.contact_id,
                                'time_sheet': sheet.pk, **values}); made += 1
        elif not e.invoice_line_id and (e.hours != Decimal(str(values['hours'])) or e.notes != values['notes']
                                        or e.is_billable != values['is_billable']):
            save_record(actor, {'model_name': 'time_entry', 'id': e.pk, 'hours': values['hours'],
                                'notes': values['notes'], 'is_billable': values['is_billable']}); changed += 1
    user = actor.user
    config = dict(sheet.config or {})
    config['lines'] = lines
    config['approval'] = {'by': {'id': user.pk, 'name': getattr(user, 'attention', '') or getattr(user, 'email', '')},
                          'dt': int(datetime.now(timezone.utc).timestamp() * 1000), 'entries': len(wanted)}
    sheet.config, sheet.status = config, APPROVED
    sheet.save(update_fields=['config', 'status'])
    return {'id': sheet.pk, 'status': sheet.status, 'entries': len(wanted),
            'made': made, 'changed': changed, 'removed': removed,
            'process_note': f'time_sheet~approve: {len(wanted)} entries ({made} made, {changed} changed, {removed} removed)'}


def register_time_sheet() -> None:
    from apps.core.services.verbs import register_command
    register('time_sheet', TimeSheetBehaviour())
    register_command('time_sheet', 'approve', approve)
