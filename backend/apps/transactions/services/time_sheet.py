"""The week sheet: its lines, the week read, and approval (Bill, 2026-12-21, revision 6).

A person's week is one TimeSheet whose ``config.lines`` are the lines of My Week: what the work is
(a time item, with an optional project or action), where its hours go (an order line, an invoice
or a customer, or nowhere yet), whether they are billed, and the hours planned. Hours worked are
not kept on the sheet: each typed cell is a TimeEntry (source typed, ``line_key`` = the line's
key), and the clock writes its own entries (source clock).

  time_sheet~week      the lines, the week's entries by day, the clock rows, the cells that hold
                       both typed and clock hours, and the +/- of each invoice line; writes nothing
  time_sheet~approve   an admin stamps the week's unapproved entries (Q479: approval is per entry)

Days. A beginning is 00:01 in the company's time (company profile ``regional.timezone``),
stored as UTC epoch ms and shown in the reader's local time (Bill, 2026-12-14). A sheet's
``dt_begin`` is 00:01 on its Monday; day ``i`` of a line is 00:01 on Monday + i days.
"""
from __future__ import annotations

from types import SimpleNamespace

import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from apps.core.services.behaviours import HookContext, ModelBehaviour, register
from apps.core.services.door import Refused

DAYS = 7
WORK = ('order_line', 'project_id', 'action_id', 'item_id')
#: Where a line's hours go: at most one (an order line, an invoice, a customer); none = not yet.
DESTINATION = ('order_line', 'invoice_id', 'customer_id')
LINE = ('key', 'item_id', 'project_id', 'action_id') + DESTINATION + ('is_billable', 'planned', 'is_kept')
#: A line's fields that its typed entries carry too.
ON_ENTRY = ('item_id', 'project_id', 'action_id') + DESTINATION + ('is_billable',)
#: The purpose of every time item, paid or unpaid (Bill, 2026-12-19: "Paid or unpaid should make no
#: difference ... users will have decision authority"). Whether its time is usually billed is
#: item.config.service.billing.is_billable: a guess for a new row, which the person may change.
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


def new_key() -> str:
    return uuid.uuid4().hex[:12]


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


def _id(value, where: str, name: str) -> Optional[int]:
    if value in (None, '', 0):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        raise Refused(400, 'sheet_line', f'{where}: {name} "{value}" is not an id.', {'field': name})


def tidy_lines(lines, held=()) -> List[dict]:
    """The sheet's lines, each with a key, its work, at most one destination, and seven planned
    positions. The same work may be on several lines, each going somewhere else. ``held`` is the
    lines as they stood: what one of them already named may have been deleted since, and does not
    stop the rest of the week being saved (L5-003); what is newly named must exist."""
    before = {l.get('key'): l for l in held or [] if isinstance(l, dict)}
    from apps.transactions.services.time_entry import check_destination
    out, keys = [], set()
    for n, line in enumerate(lines or [], start=1):
        where = f'Line {n}'
        if not isinstance(line, dict):
            raise Refused(400, 'sheet_line', f'{where} is not a line of the sheet.', {'line': n})
        tidy = {k: _id(line.get(k), where, k) for k in WORK + DESTINATION[1:]}
        if not any(tidy[k] for k in WORK):
            raise Refused(400, 'sheet_needs_work', f'{where}: say what the hours are for: a time item, a project, '
                          f'an action or an order line.', {'line': n})
        key = str(line.get('key') or '').strip() or new_key()
        was = before.get(key) or {}
        check_destination({'order_line_id': tidy['order_line'], 'invoice_id': tidy['invoice_id'],
                           'customer_id': tidy['customer_id']},
                          exists=any(tidy[k] != was.get(k) for k in DESTINATION))
        if len(key) > 40:
            raise Refused(400, 'sheet_line_key', f'{where}: a line key is at most 40 characters.', {'line': n})
        if key in keys:
            raise Refused(409, 'sheet_line_key_twice', f'{where} has the key of a line above it. '
                          f'Each line has its own key.', {'line': n, 'key': key})
        keys.add(key)
        out.append({'key': key, **tidy, 'is_billable': line.get('is_billable'),
                    'planned': [_hours(v, where) for v in _week(line.get('planned'), where, None)],
                    'is_kept': bool(line.get('is_kept'))})
    items = _items((line['item_id'] for line in out), {l.get('item_id') for l in before.values()})
    for line in out:
        said = line['is_billable']
        line['is_billable'] = billable_guess(items.get(line['item_id'])) if said is None else bool(said)
    return [{k: line[k] for k in LINE} for line in out]


def billable_guess(item) -> bool:
    """Whether time on an item is usually billed: what the item says, and yes when it says nothing."""
    service = (item.config or {}).get('service') if item is not None and isinstance(item.config, dict) else None
    billing = service.get('billing') if isinstance(service, dict) else None
    return not (isinstance(billing, dict) and billing.get('is_billable') is False)


def _items(ids, held=frozenset()) -> dict:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    from apps.products.models import Item
    found = {item.pk: item for item in Item.objects.filter(pk__in=ids)}
    missing = ids - set(found) - set(held)
    if missing:
        raise Refused(400, 'sheet_item_not_found', f'There is no item {sorted(missing)[0]}.', {'items': sorted(missing)})
    return found


class TimeSheetBehaviour(ModelBehaviour):
    NEW_REQUIRES = ('dt_begin',)
    NEW_ACCEPTS = ('contact', 'config')

    def before_save(self, ctx: HookContext) -> None:
        from apps.transactions.models.time_sheet import OPEN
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
        if not ctx.is_update and not config.get('lines'):
            config['lines'] = _carried_lines(obj)          # last week's lines: a guess beats a blank
        # A save that leaves config alone has no ``was`` for it: the lines are the ones held.
        held = ((ctx.was or {}).get('config', obj.config) or {}) if ctx.is_update else {}
        config['lines'] = tidy_lines(config.get('lines'), held.get('lines') or ())
        if ctx.is_update and ctx.actor.kind != 'system':
            _applied_lines_unchanged(ctx, config['lines'])
        _time_items_only(ctx, config['lines'])
        config.pop('approval', None)                       # approval is per entry now (Q479)
        obj.config = config
        if obj.status != 'delete':
            obj.status = OPEN

    def after_save(self, ctx: HookContext) -> None:
        """A line that now says other work, another destination or billable carries its typed
        hours with it, except hours already on an invoice, which stay where they were billed."""
        if not ctx.is_update:
            return
        was = {l.get('key'): l for l in (((ctx.was or {}).get('config') or {}).get('lines') or [])
               if isinstance(l, dict)}
        starred = [l for l in (ctx.obj.config or {}).get('lines') or []
                   if l.get('is_kept') and not (was.get(l.get('key')) or {}).get('is_kept')]
        if starred and ctx.actor.kind != 'system':
            added = star_forward(ctx.obj, starred)
            if added:
                ctx.messages.append(f'Starred: added to {added} later week(s) already made.')
        for line in (ctx.obj.config or {}).get('lines') or []:
            before = was.get(line['key'])
            if before is None or all(before.get(k) == line[k] for k in ON_ENTRY):
                continue
            left = follow_line(ctx.actor, ctx.obj, line)
            if left:
                ctx.messages.append(f'{left} day(s) of this line are on an invoice and stay where they were billed. '
                                    f'Hours typed from now on go to the line as it is.')


def star_forward(sheet, lines: List[dict]) -> int:
    """A newly starred line joins the person's weeks already made from now on: the current week and
    later ones, never a past week (Q527, Bill 2026-12-23: "just current and future"). Same key, so its
    hours line up week to week; nothing planned. The number of weeks it was added to."""
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    from django.utils import timezone
    now_week = week_begin(int(timezone.now().timestamp() * 1000))
    added = 0
    for later in type(sheet).objects.filter(contact_id=sheet.contact_id,
                                            dt_begin__gt=sheet.dt_begin, dt_begin__gte=now_week).order_by('dt_begin'):
        have = [l for l in (later.config or {}).get('lines') or [] if isinstance(l, dict)]
        keys = {l.get('key') for l in have}
        new = [{**{k: l.get(k) for k in LINE}, 'planned': [None] * DAYS} for l in lines if l.get('key') not in keys]
        if not new:
            continue
        save_record(Actor.system(source='command'), {'model_name': 'time_sheet', 'id': later.pk,
                                                     'config': {**(later.config or {}), 'lines': [*have, *new]}})
        added += 1
    return added


def follow_line(actor, sheet, line: dict) -> int:
    """Bring the line's unbilled typed entries into line with it; the number left billed."""
    from apps.core.services.save import save_record
    from apps.transactions.models import TimeEntry
    from apps.transactions.models.time_entry import TYPED
    entries = TimeEntry.objects.filter(contact_id=sheet.contact_id, source=TYPED, line_key=line['key'],
                                       dt_begin__gte=sheet.dt_begin, dt_begin__lt=week_end(sheet.dt_begin))
    left = 0
    for entry in entries:
        if entry.invoice_line_id:
            left += 1
            continue
        values = {('item' if k == 'item_id' else k): (line[k] if line[k] is not None else {'mode': 'delete'})
                  for k in ON_ENTRY}
        save_record(actor, {'model_name': 'time_entry', 'id': entry.pk, **values})
    return left


def _carried_lines(obj) -> List[dict]:
    """The lines a new week starts with, from the person's latest week before it: the lines kept
    there (★), or with none kept, all of them. A line keeps its key, so its hours line up week to
    week. Work since deleted is left out; nothing is planned yet."""
    last = (type(obj).objects.filter(contact_id=obj.contact_id, dt_begin__lt=obj.dt_begin)
            .order_by('-dt_begin').first())
    lines = [l for l in ((last.config or {}).get('lines') or []) if isinstance(l, dict)] if last else []
    kept = [l for l in lines if l.get('is_kept')]
    return _still_there([{**{k: l.get(k) for k in LINE}, 'planned': [None] * DAYS} for l in (kept or lines)])


def gone(lines: List[dict]) -> List[List[str]]:
    """For each line, which of the things it names (its item, order line, invoice, customer) are deleted."""
    from apps.orgs.models import OrgBase
    from apps.products.models import Item
    from apps.transactions.models import Invoice, OrderLine
    models = {'item_id': Item, 'order_line': OrderLine, 'invoice_id': Invoice, 'customer_id': OrgBase}
    held = {k: set(m.objects.filter(pk__in=[l[k] for l in lines if l.get(k)]).values_list('pk', flat=True))
            for k, m in models.items()}
    return [[k for k, ids in held.items() if l.get(k) and int(l[k]) not in ids] for l in lines]


def _still_there(lines: List[dict]) -> List[dict]:
    return [l for l, missing in zip(lines, gone(lines)) if not missing]


def stored_lines(sheet) -> List[dict]:
    """The sheet's lines as they are kept, each naming in ``gone`` what it points to that is deleted, so
    the week still opens and the person can send the line somewhere else (L5-003). Checks nothing."""
    lines = [{**{k: l.get(k) for k in LINE}, 'planned': l.get('planned') or [None] * DAYS}
             for l in (sheet.config or {}).get('lines') or [] if isinstance(l, dict)]
    return [{**l, 'gone': missing} for l, missing in zip(lines, gone(lines))]


def week_end(dt_begin: int) -> int:
    """00:01 on the Monday after the week that begins at ``dt_begin``."""
    return day_begin(company_day(dt_begin) + timedelta(days=DAYS))


def week_entries(sheet):
    """The person's entries that count in the sheet's week (Q475: an entry counts on its start date)."""
    from apps.transactions.models import TimeEntry
    return TimeEntry.objects.filter(contact_id=sheet.contact_id, dt_begin__gte=sheet.dt_begin,
                                    dt_begin__lt=week_end(sheet.dt_begin))


def counts(entry) -> bool:
    """Hours that count somewhere: not dismissed, and not flagged for deletion."""
    from apps.transactions.services.time_entry import FLAGGED
    return not entry.is_dismissed and entry.status != FLAGGED


def is_running(entry) -> bool:
    from apps.transactions.models.time_entry import CLOCK
    return entry.source == CLOCK and entry.dt_end is None


def both(entries) -> List[dict]:
    """The cells that hold both typed and clock hours (Q478, Q496): the same day, and the same
    action or order line. People sort these out; the server only names them."""
    from apps.transactions.models.time_entry import CLOCK
    found: Dict[tuple, Dict[str, list]] = {}
    for e in entries:
        if not counts(e):
            continue
        for what, pk in (('action_id', e.action_id), ('order_line', e.order_line_id)):
            if pk:
                cell = found.setdefault((company_day(e.dt_begin), what, pk), {'typed': [], 'clock': []})
                cell['clock' if e.source == CLOCK else 'typed'].append(e)
    out, seen = [], set()
    for (day, what, pk), cell in sorted(found.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2])):
        if not (cell['typed'] and cell['clock']):
            continue
        ids = (frozenset(e.pk for e in cell['typed']), frozenset(e.pk for e in cell['clock']))
        if ids in seen:
            continue
        seen.add(ids)
        out.append({'day': day.isoformat(), what: pk,
                    'typed': float(sum((e.hours for e in cell['typed']), Decimal('0'))),
                    'clock': float(sum((e.hours for e in cell['clock']), Decimal('0'))),
                    'line_keys': sorted({e.line_key for e in cell['typed']}),
                    'entries': sorted(ids[0] | ids[1])})
    return out


def week(ctx) -> Dict[str, Any]:
    """Everything My Week shows. A read: writes nothing.

    lines       the sheet's lines, each naming in ``gone`` what it points to that was deleted
    days        each day's 00:01, Monday to Sunday
    entries     each of the week's entries with its day (0 Monday), source, and whether it is
                approved, billed, running, and on a line of this sheet (``on_line``: typed hours
                whose line is gone are shown, not hidden)
    clock       the clock's hours by action, seven days each, read-only beside the typed lines
    both        the cells holding both typed and clock hours
    invoices    for each invoice line whose newest hours are in this week: its quantity, the
                rounded hours it took, and the difference (+ billed more than worked)
    """
    from apps.core.models import Action
    from apps.core.services.action_clock import action_name
    from apps.transactions.models.time_entry import CLOCK
    sheet = ctx.obj
    monday = company_day(sheet.dt_begin)
    lines = stored_lines(sheet)
    keys = {l['key'] for l in lines}
    entries = list(week_entries(sheet).order_by('dt_begin', 'id'))
    actions = {a.pk: a for a in Action.objects.filter(pk__in={e.action_id for e in entries if e.action_id})}
    rows, clock = [], {}
    for e in entries:
        day = (company_day(e.dt_begin) - monday).days
        rows.append({'id': e.pk, 'source': e.source, 'day': day, 'line_key': e.line_key, 'hours': float(e.hours),
                     'dt_begin': e.dt_begin, 'dt_end': e.dt_end, 'percent_active': e.percent_active,
                     'item_id': e.item_id, 'project_id': e.project_id, 'action_id': e.action_id,
                     'action': action_name(actions[e.action_id]) if e.action_id in actions else '',
                     'order_line': e.order_line_id, 'invoice_id': e.invoice_id, 'customer_id': e.customer_id,
                     'is_billable': e.is_billable, 'is_dismissed': e.is_dismissed, 'status': e.status,
                     'is_approved': bool(e.dt_approved), 'is_billed': bool(e.invoice_line_id),
                     'is_applied': bool(e.dt_applied),
                     'invoice_line': e.invoice_line_id, 'is_running': is_running(e), 'notes': e.notes,
                     'version': e.version,
                     'on_line': e.source == CLOCK or e.line_key in keys})
        if e.source == CLOCK and counts(e):
            row = clock.setdefault(e.action_id, {'action_id': e.action_id, 'action': rows[-1]['action'],
                                                 'hours': [0.0] * DAYS, 'entries': []})
            row['hours'][day] = round(row['hours'][day] + float(e.hours), 2)
            row['entries'].append(e.pk)
    return {'id': sheet.pk, 'contact': sheet.contact_id, 'dt_begin': sheet.dt_begin,
            'days': [day_begin(monday + timedelta(days=i)) for i in range(DAYS)],
            'lines': lines, 'entries': rows, 'clock': list(clock.values()), 'both': both(entries),
            'invoices': _invoice_balances(sheet, entries)}


def _invoice_balances(sheet, entries) -> List[dict]:
    """quantity.active - the rounded hours taken, for each invoice line whose newest entry is in
    this week: shown once, on the line and week of that entry."""
    from apps.transactions.models import InvoiceLine, TimeEntry
    from apps.transactions.services.time_entry import billed_hours
    ids = {e.invoice_line_id for e in entries if e.invoice_line_id}
    if not ids:
        return []
    taken: Dict[int, list] = {}
    for e in TimeEntry.objects.filter(invoice_line_id__in=ids):
        taken.setdefault(e.invoice_line_id, []).append(e)
    out, end = [], week_end(sheet.dt_begin)
    for line in InvoiceLine.objects.select_related('invoice').filter(pk__in=ids).order_by('pk'):
        group = taken.get(line.pk) or []
        newest = max(group, key=lambda e: (e.dt_begin, e.pk))
        if not (newest.contact_id == sheet.contact_id and sheet.dt_begin <= newest.dt_begin < end):
            continue
        hours = sum((billed_hours(e) for e in group), Decimal('0'))
        quantity = Decimal(str((line.quantity or {}).get('active') or 0))
        out.append({'invoice_line': line.pk, 'invoice_id': line.invoice_id, 'invoice': line.invoice.ida,
                    'quantity': float(quantity), 'hours': float(hours), 'difference': float(quantity - hours),
                    'line_key': newest.line_key, 'action_id': newest.action_id,
                    'day': (company_day(newest.dt_begin) - company_day(sheet.dt_begin)).days})
    return out


def approve(ctx) -> Dict[str, Any]:
    """An admin approves the week's hours, entry by entry (Q479). {entries?: [ids]} approves only
    those; with none named, every unapproved entry of the week. Running clocks, dismissed and
    flagged hours, and billed hours are left out. Names the cells holding both typed and clock
    hours, for the person approving to look at."""
    from django.db.models import Q
    from apps.core.services import access
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    from apps.core.services.action_clock import now_ms
    sheet, data = ctx.obj, ctx.data or {}
    if not access.is_admin(ctx.actor):
        raise Refused(403, 'approve_needs_admin', 'Hours are approved by an admin.', {})
    waiting = week_entries(sheet).filter(Q(dt_approved=0) | Q(dt_approved__isnull=True), invoice_line__isnull=True)
    if data.get('entries') is not None:
        try:
            chosen = {int(i) for i in data['entries']}
        except (TypeError, ValueError):
            raise Refused(400, 'approve_entries', 'Name the hours by their ids: entries.', {})
        waiting = waiting.filter(pk__in=chosen)
    entries = list(waiting.order_by('dt_begin', 'id'))
    running = [e.pk for e in entries if is_running(e)]
    now, approved = now_ms(), []
    for e in entries:
        if is_running(e) or not counts(e):
            continue
        save_record(Actor.system(source='command'), {'model_name': 'time_entry', 'id': e.pk},
                    server_set={'dt_approved': now})
        approved.append(e.pk)
    return {'id': sheet.pk, 'approved': len(approved), 'entries': approved, 'running': running,
            'both': both(list(week_entries(sheet))),
            'process_note': f'time_sheet~approve: {len(approved)} entries approved, {len(running)} running clock(s) left out'}


def _time_items_only(ctx, lines) -> None:
    """A week takes only time items: an item whose purpose is not time-tracking is refused, with a
    coaching note (Q526, Bill 2026-12-23: "should refuse items that are not purpose = time-tracking").
    Only an item newly named on a line is checked; a stored line is left until it is changed."""
    from apps.products.models import Item
    was = {l.get('key'): l.get('item_id') for l in (((ctx.was or {}).get('config') or {}).get('lines') or [])
           if isinstance(l, dict)}
    named = {int(l['item_id']) for l in lines if l.get('item_id') and was.get(l.get('key')) != l.get('item_id')}
    if not named:
        return
    wrong = list(Item.objects.filter(pk__in=named).exclude(purpose=TIME_TRACKING).values_list('ida', 'name', 'purpose'))
    if wrong:
        ida, name, purpose = wrong[0]
        raise Refused(400, 'time_item_purpose', f'{name or ida} is not a time item (its purpose is '
                      f'"{purpose or "none"}"), so My Week does not take it. Choose a time item, or ask an admin '
                      'to make one: an item with purpose time-tracking.', {'items': [w[0] for w in wrong]})


def _applied_lines_unchanged(ctx, lines) -> None:
    """A line whose hours are applied or billed keeps its work, destination and billable: the document
    decides from then on (Bill, 2026-12-23: "Once applied, they should be locked to change. Any changes
    would require a new line")."""
    from django.db.models import Q
    from apps.transactions.models import TimeEntry
    was = {l.get('key'): l for l in (((ctx.was or {}).get('config') or {}).get('lines') or []) if isinstance(l, dict)}
    done = set(TimeEntry.objects.filter(time_sheet_id=ctx.obj.pk).filter(
        Q(dt_applied__gt=0) | Q(invoice_line__isnull=False)).values_list('line_key', flat=True))
    for line in lines:
        before = was.get(line.get('key'))
        if line.get('key') in done and before and any(before.get(k) != line.get(k) for k in ON_ENTRY):
            raise Refused(409, 'time_line_applied', 'This line\'s hours are applied: change them on the order or '
                          'invoice. Hours that go somewhere else go on a new line (+).', {'line_key': line.get('key')})


def _deleted(what: str, line: dict) -> Refused:
    return Refused(409, 'time_destination_not_found', f'The {what} this line goes to was deleted. Choose another '
                   'place in Goes to, then apply.', {'line_key': line.get('key')})


def apply(ctx) -> Dict[str, Any]:
    """My Week's Apply (Bill, 2026-12-23; Q532, Q533): a line's approved hours go to its order or invoice,
    and the line locks. {line: key}. To an order: onto the order's line of each item (added when missing,
    raised with a note), and invoicing stays the person's own Workflow on the order. To an invoice: added
    as Add Time adds them. Hours for a customer are taken on the customer's order or invoice, Workflow
    → Add Time (Q534: we do not guess). Anyone who edits time may apply; only approved hours go."""
    from apps.core.services.door import Actor
    from apps.transactions.models import Invoice, OrderLine, TimeEntry
    from apps.transactions.services import time_billing
    sheet, data = ctx.obj, ctx.data or {}
    line = next((l for l in (sheet.config or {}).get('lines') or [] if l.get('key') == data.get('line')), None)
    if line is None:
        raise Refused(400, 'apply_needs_line', 'Say which line to apply: line.', {})
    if line.get('customer_id') or not (line.get('order_line') or line.get('invoice_id')):
        raise Refused(400, 'apply_needs_document', 'Apply sends hours to an order or an invoice named in Goes to. '
                      'Hours for a customer are taken on one of the customer\'s orders or invoices: '
                      'Workflow → Add Time.', {'line_key': line.get('key')})
    entries = list(TimeEntry.objects.filter(time_sheet_id=sheet.pk, line_key=line['key'], invoice_line__isnull=True,
                                            dt_applied=0, is_dismissed=False, hours__gt=0)
                   .exclude(status='delete').order_by('dt_begin', 'id'))
    ready = [e for e in entries if e.dt_approved and e.is_billable]
    waiting = [e for e in entries if not e.dt_approved]
    if not ready:
        raise Refused(409, 'nothing_to_apply', 'No approved hours on this line to apply. '
                      + (f'{len(waiting)} day(s) wait for an admin\'s approval.' if waiting else ''), {})
    if line.get('invoice_id'):
        invoice = Invoice.objects.filter(pk=line['invoice_id']).first()
        if invoice is None:
            raise _deleted('invoice', line)
        done = time_billing.add_time(SimpleNamespace(obj=invoice, data={'entries': [e.pk for e in ready]},
                                                     actor=Actor.system(source='command')))
        where = invoice.ida
    else:
        # The line says where its hours go, not whichever of its days came first (L5-002).
        order_line = OrderLine.objects.select_related('order').filter(pk=line['order_line']).first()
        if order_line is None:
            raise _deleted('order line', line)
        done = time_billing.apply_to_order(ready, order_line.order)
        where = done['order']
    hours = float(sum(e.hours for e in ready))
    said = f'{hours:g} hours applied to {where}. The line is locked: change these hours on {where}; ' \
           'new hours go on a new line (+).'
    if waiting:
        said += f' {len(waiting)} day(s) are not approved yet and were left on the line.'
    return {'id': sheet.pk, 'applied': len(ready), 'hours': hours, 'to': where, 'message': said,
            'process_note': f'time_sheet~apply: {hours:g} hours of line {line["key"]} to {where}'}


def register_time_sheet() -> None:
    from apps.core.services.verbs import register_command
    register('time_sheet', TimeSheetBehaviour())
    from apps.core.services.verbs import Holds
    # A sheet's week is its person's time entries: each part goes to a caller as their role reads
    # time entries, and a row only when they could read that entry (F7).
    both_cells = Holds('time_entry', says=('day', 'typed', 'clock', 'line_keys', 'entries'))
    entries = Holds('time_entry', by='id', says=('day', 'on_line', 'is_running'),
                    shows={'action': 'action_id', 'is_approved': 'dt_approved', 'is_billed': 'invoice_line_id',
                           'is_applied': 'dt_applied'})
    clock = Holds('time_entry', says=('entries',), shows={'action': 'action_id'})
    balances = Holds('invoice_line', by='invoice_line', says=('invoice_line', 'day', 'line_key'),
                     shows={'invoice': 'invoice_id', 'quantity': 'quantity.active', 'hours': 'quantity.active',
                            'difference': 'quantity.active', 'action_id': 'time_entry:action_id'})
    register_command('time_sheet', 'approve', approve, says=('approved', 'entries', 'running'),
                     holds={'both': both_cells}, posts=('time_entry',))
    register_command('time_sheet', 'week', week, says=('days',), shows={'lines': 'config.lines'},
                     holds={'entries': entries, 'clock': clock, 'both': both_cells, 'invoices': balances})
    register_command('time_sheet', 'apply', apply, says=('applied', 'hours', 'to', 'message'),
                     # The hours go onto the order or the invoice the line names, as the server (apply, below).
                     posts=('time_entry', 'order', 'order_line', 'invoice', 'invoice_line', 'action', 'item'))
