"""Action clock time on a person's week sheet (Bill, 2026-12-17).

A clock span on an action (``action.config.times.entries[]``) is pending until it is put on a
row of the week sheet. Linking a span adds its hours to that row on the span's day and stamps
the span with where it went (``span.linked``), so it is counted once. The sheet and the action
list each other in ``refs.links`` ("the records can be cross linked in their refs").

  time_sheet~spans     the person's spans in the sheet's week, pending and linked; writes nothing
  time_sheet~link      chosen spans onto one row (an order line, a project or a time item)
  time_sheet~unlink    chosen spans taken back: their hours come off the row
  time_sheet~dismiss   chosen spans accounted for with no hours on any row (Bill, 2026-12-17:
                       "There will be a lot of noise with people trying to use action.time")
  time_sheet~transfer  every pending span whose action names an order and a line goes to that
                       line ("on command, any action.time with valid order values could be auto
                       transferred into the right order and line, moved from pending to linked")

Hours (Bill, 2026-12-17, Q249: "we need these as setting.company values set to quarter hour
and percent active true"): the company profile's ``time`` section says how a span becomes
hours. ``round_minutes`` (15) is the step it is rounded to, never less than one step; 0 keeps
the elapsed time to the hundredth of an hour. ``percent_active`` (true) counts only the share
of the span the person marked active. The person can change the cell after; taking a span back
removes exactly what linking added.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from django.db.models import F

from apps.core.services.action_clock import action_name
from apps.core.services.door import Refused
from apps.transactions.services import time_sheet as sheets

HOUR_MS = 3600000
ROW = ('order_line', 'project_id', 'item_id')


#: What the company profile's ``time`` section holds when it says nothing.
RULES = {'round_minutes': 15, 'percent_active': True}


def rules() -> dict:
    from apps.core.services.company_profile import company_config
    return {**RULES, **{k: v for k, v in company_config('time').items() if k in RULES}}


def span_hours(span: dict) -> float:
    ms = span.get('elapsed_ms')
    if ms is None and span.get('dt_in') and span.get('dt_out'):
        ms = span['dt_out'] - span['dt_in']
    if not ms or ms <= 0:
        return 0.0
    rule = rules()
    hours = ms / HOUR_MS
    if rule['percent_active']:
        share = span.get('percent_active')
        hours *= (100 if share is None else max(0, min(100, share))) / 100
    try:
        step = max(0.0, float(rule['round_minutes'] or 0)) / 60
    except (TypeError, ValueError):
        raise Refused(400, 'company_time_rounding', f'Company profile time.round_minutes '
                      f'"{rule["round_minutes"]}" is not a number of minutes (15 for a quarter hour).', {})
    if not hours:
        return 0.0
    return round(max(step, round(hours / step) * step), 2) if step else round(hours, 2)


def _bill_line(action) -> Tuple[Optional[dict], Optional[int]]:
    """The order an action bills to, and the line its time goes on: the line it names, or the
    order's only line. (None, None) when the action names no order."""
    bill = (action.config or {}).get('billable') if isinstance(action.config, dict) else None
    if not (isinstance(bill, dict) and bill.get('record_id') and bill.get('is_billable', True)):
        return None, None
    order = {'id': bill['record_id'], 'ida': bill.get('ida') or '', 'company': bill.get('company') or ''}
    line = bill.get('order_line')
    if not line:
        from apps.transactions.models import OrderLine
        lines = list(OrderLine.objects.filter(order_id=bill['record_id']).values_list('pk', flat=True)[:2])
        line = lines[0] if len(lines) == 1 else None
    return order, line


def _actions(contact_id: int):
    from apps.core.models import Action
    return Action.objects.filter(config__times__entries__contains=[{'who': contact_id}])


def _mine(action, contact_id: int) -> List[dict]:
    times = (action.config or {}).get('times') if isinstance(action.config, dict) else None
    return [s for s in ((times or {}).get('entries') or [])
            if isinstance(s, dict) and s.get('who') == contact_id and s.get('dt_in') and s.get('dt_out')]


def _row(action, span: dict, sheet) -> dict:
    order, line = _bill_line(action)
    return {'action_id': action.pk, 'action': action_name(action), 'id': span.get('id'),
            'dt_in': span['dt_in'], 'day': (sheets.company_day(span['dt_in']) - sheets.company_day(sheet.dt_begin)).days,
            'hours': span_hours(span), 'reason': span.get('reason') or '', 'order': order,
            'order_line': line, 'linked': span.get('linked') or None}


def spans(ctx) -> Dict[str, Any]:
    """The sheet person's finished clock spans: this week's, pending and linked, and the
    unassigned ones of other weeks, each with its week (Bill, 2026-12-17: "a button to show all
    unassigned action time ... so the user can go to that time week")."""
    sheet = ctx.obj
    pending, linked, other = [], [], []
    for action in _actions(sheet.contact_id):
        for span in _mine(action, sheet.contact_id):
            link = span.get('linked') if isinstance(span.get('linked'), dict) else None
            if link and link.get('time_sheet') == sheet.pk:
                linked.append(_row(action, span, sheet))
            elif link:
                continue
            elif sheets.week_begin(span['dt_in']) == sheet.dt_begin:
                pending.append(_row(action, span, sheet))
            else:
                # unassigned time of another week: shown on request, placed on that week's sheet
                other.append({**_row(action, span, sheet), 'week': sheets.week_begin(span['dt_in'])})
    order = lambda r: (r['dt_in'], r['action_id'])   # noqa: E731
    return {'id': sheet.pk, 'pending': sorted(pending, key=order), 'linked': sorted(linked, key=order),
            'other_weeks': sorted(other, key=order)}


def _wanted(ctx) -> List[Tuple[int, str]]:
    named = (ctx.data or {}).get('spans')
    if not isinstance(named, list) or not named:
        raise Refused(400, 'spans_needed', 'Choose the time to move: spans, each {action_id, id}.', {})
    try:
        return [(int(s['action_id']), str(s['id'])) for s in named]
    except (KeyError, TypeError, ValueError):
        raise Refused(400, 'spans_needed', 'Each span is named by its action_id and its id.', {})


def _target(data: dict) -> dict:
    line = data.get('line') if isinstance(data.get('line'), dict) else {}
    work = {k: (int(line[k]) if line.get(k) else None) for k in ROW}
    if not any(work.values()):
        raise Refused(400, 'link_needs_row', 'Say which row the time goes on: an order line, a project '
                      'or a time item.', {})
    if work['order_line']:
        work['project_id'] = work['item_id'] = None
    return work


class _Sheet:
    """The sheet's lines while spans move on and off them, and the actions changed with them."""

    def __init__(self, ctx):
        self.ctx, self.sheet = ctx, ctx.obj
        self.lines = sheets.tidy_lines((self.sheet.config or {}).get('lines'))
        self.actions: Dict[int, Any] = {}
        self.moved = 0
        self.hours_changed = False

    def span(self, action_id: int, span_id: str) -> Tuple[Any, dict]:
        from apps.core.models import Action
        action = self.actions.get(action_id) or Action.objects.select_for_update().filter(pk=action_id).first()
        found = next((s for s in (_mine(action, self.sheet.contact_id) if action else [])
                      if str(s.get('id')) == span_id), None)
        if found is None:
            raise Refused(404, 'span_not_found', f'Action {action_id} has no finished clock time {span_id} '
                          f'for this person.', {'action_id': action_id, 'id': span_id})
        self.actions[action_id] = action
        return action, found

    def add(self, action, span: dict, work: Optional[dict]) -> None:
        """The span onto a row; with no row it is dismissed: accounted for, no hours anywhere."""
        if isinstance(span.get('linked'), dict):
            raise Refused(409, 'span_already_linked', f'That time on "{action_name(action)}" is already on a time '
                          f'sheet. Take it back first to move it.', {'action_id': action.pk, 'id': span.get('id')})
        if sheets.week_begin(span['dt_in']) != self.sheet.dt_begin:
            raise Refused(400, 'span_other_week', f'That time on "{action_name(action)}" is in another week. '
                          f'Open that week to put it on a row.', {'action_id': action.pk, 'id': span.get('id')})
        day = (sheets.company_day(span['dt_in']) - sheets.company_day(self.sheet.dt_begin)).days
        self.moved += 1
        if work is None:
            span['linked'] = {'time_sheet': self.sheet.pk, 'day': day, 'hours': 0, 'dismissed': True}
            return
        hours = span_hours(span)
        self.hours_changed = True
        key = sheets.work_key(work['order_line'], work['project_id'], None, work['item_id'])
        line = next((l for l in self.lines if sheets.line_key(l) == key), None)
        if line is None:
            items = sheets._items([work['item_id']])
            line = {**work, 'action_id': None, 'is_billable': sheets.billable_guess(items.get(work['item_id'])),
                    'hours': [None] * sheets.DAYS, 'planned': [None] * sheets.DAYS, 'notes': [''] * sheets.DAYS}
            self.lines.append(line)
        line['hours'][day] = round((line['hours'][day] or 0) + hours, 2)
        span['linked'] = {'time_sheet': self.sheet.pk, 'day': day, 'hours': hours, **work}

    def fits(self, span: dict, work: dict) -> bool:
        """Whether the row's day still holds 24 hours or fewer with this span on it."""
        day = (sheets.company_day(span['dt_in']) - sheets.company_day(self.sheet.dt_begin)).days
        key = sheets.work_key(work['order_line'], work['project_id'], None, work['item_id'])
        line = next((l for l in self.lines if sheets.line_key(l) == key), None)
        return ((line['hours'][day] if line else None) or 0) + span_hours(span) <= 24

    def take_back(self, action, span: dict) -> None:
        link = span.get('linked') if isinstance(span.get('linked'), dict) else None
        if not link or link.get('time_sheet') != self.sheet.pk:
            raise Refused(409, 'span_not_on_sheet', f'That time on "{action_name(action)}" is not on this sheet.',
                          {'action_id': action.pk, 'id': span.get('id')})
        key = sheets.work_key(link.get('order_line'), link.get('project_id'), None, link.get('item_id'))
        line = None if link.get('dismissed') else next((l for l in self.lines if sheets.line_key(l) == key), None)
        if line is not None:
            self.hours_changed = True
            left = round((line['hours'][link['day']] or 0) - (link.get('hours') or 0), 2)
            line['hours'][link['day']] = left if left > 0 else None
        span.pop('linked', None)
        self.moved += 1

    def write(self) -> None:
        """The sheet, the actions, and each side's refs.links."""
        from apps.core.models import Action
        from apps.core.services.reciprocal_links import set_side
        from apps.transactions.models.time_sheet import OPEN
        sheet = self.sheet
        lines = sheets.tidy_lines(self.lines)              # more than 24 hours in a day is refused here
        sheet.config = {**(sheet.config or {}), 'lines': lines}
        if self.hours_changed:
            sheet.status = OPEN                            # its entries no longer match it
        sheet.save(update_fields=['config', 'status'])
        for action in self.actions.values():
            Action.objects.filter(pk=action.pk).update(config=action.config, version=F('version') + 1)
            on_sheet = any(isinstance(s.get('linked'), dict) and s['linked'].get('time_sheet') == sheet.pk
                           for s in _mine(action, sheet.contact_id))
            set_side(type(sheet), sheet.pk, 'action', action.pk, on_sheet)
            set_side(Action, action.pk, 'time_sheet', sheet.pk, on_sheet)


def link(ctx) -> Dict[str, Any]:
    """Put chosen clock spans of actions on one row of the week sheet: their hours are added on each span's day."""
    work, moving = _target(ctx.data or {}), _Sheet(ctx)
    for action_id, span_id in _wanted(ctx):
        moving.add(*moving.span(action_id, span_id), work)
    moving.write()
    return {'id': ctx.obj.pk, 'linked': moving.moved, 'process_note': f'time_sheet~link: {moving.moved} clock span(s) put on a row'}


def unlink(ctx) -> Dict[str, Any]:
    """Take chosen clock spans back off the week sheet: the hours each added come off its row."""
    moving = _Sheet(ctx)
    for action_id, span_id in _wanted(ctx):
        moving.take_back(*moving.span(action_id, span_id))
    moving.write()
    return {'id': ctx.obj.pk, 'unlinked': moving.moved, 'process_note': f'time_sheet~unlink: {moving.moved} clock span(s) taken back'}


def dismiss(ctx) -> Dict[str, Any]:
    """Account for chosen clock spans with no hours on any row of the week sheet."""
    moving = _Sheet(ctx)
    for action_id, span_id in _wanted(ctx):
        moving.add(*moving.span(action_id, span_id), None)
    moving.write()
    return {'id': ctx.obj.pk, 'dismissed': moving.moved, 'process_note': f'time_sheet~dismiss: {moving.moved} clock span(s) dismissed'}


def transfer(ctx) -> Dict[str, Any]:
    """Every pending span of the week whose action names an order and a line goes on that line.
    A span whose action names no order, or an order with several lines and none chosen, stays
    pending for the person to place."""
    moving, left, too_long = _Sheet(ctx), 0, []
    for row in spans(ctx)['pending']:
        if not row['order_line']:
            left += 1
            continue
        action, span = moving.span(row['action_id'], str(row['id']))
        work = {'order_line': row['order_line'], 'project_id': None, 'item_id': None}
        if not moving.fits(span, work):
            left += 1                                  # one forgotten clock does not hold back the rest
            too_long.append({'action_id': action.pk, 'action': action_name(action), 'hours': row['hours']})
            continue
        moving.add(action, span, work)
    if moving.moved:
        moving.write()
    return {'id': ctx.obj.pk, 'linked': moving.moved, 'pending': left, 'too_long': too_long,
            'process_note': f'time_sheet~transfer: {moving.moved} clock span(s) put on their order line, {left} left pending'}


def register_time_spans() -> None:
    from apps.core.services.verbs import register_command
    for verb, base in (('spans', spans), ('link', link), ('unlink', unlink), ('dismiss', dismiss), ('transfer', transfer)):
        register_command('time_sheet', verb, base)
