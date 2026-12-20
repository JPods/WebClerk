"""The clock on an action: the one writer of its time (Bill, 2026-12-19, Q396, Q398).

``action.config.times.entries[]`` holds spans: who, when they began, when they stopped. The
server stamps them, so a form opened before a clock was stopped cannot start it again: a save
leaves ``config.times`` as stored (save.py SERVER_KEPT_LEAVES) and these commands write it.

  action~clock_in      {reason?, running?}   start. With another of the person's clocks running it
                                             is refused and named; ``running`` says what the person
                                             chose: ``stop`` it, or ``keep`` both
  action~clock_out     {span?, dt_out?}      stop the person's clock; ``dt_out`` when it was left on
  action~clock_change  {span?, dt_in, dt_out, reason, ...}  correct a span; with none named, add a past one
  action~clock_remove  {span}                take a span off
  contact~clocks       the signed-in person's running clocks on every action; writes nothing

``span`` is a span's id. A command's body cannot call it ``id``: the route keeps that for the record.
A span that is on a week sheet keeps its times until it is taken back off the sheet: the sheet
holds the hours it added.
"""
from __future__ import annotations

import time
import uuid
from typing import Any, Dict, List

from django.db.models import F

from apps.core.services.door import Refused

HOUR_MS = 3600000
#: One span is at most a day: a longer one is a clock somebody forgot.
LONGEST_MS = 24 * HOUR_MS
#: How far a browser's clock may run ahead of the server's before a time is "in the future".
SLACK_MS = 60000
#: What a person may say about a span, beside its times.
SAID = {'reason': str, 'notes': str, 'issue': str, 'tags': list}


def now_ms() -> int:
    return int(time.time() * 1000)


def action_name(action) -> str:
    """The action's text: action.en, or whichever language it has."""
    text = action.action
    if isinstance(text, dict):
        text = text.get('en') or next((v for v in text.values() if v), '')
    return str(text or f'Action {action.pk}')


def entries_of(action) -> List[dict]:
    times = (action.config or {}).get('times') if isinstance(action.config, dict) else None
    return [s for s in ((times or {}).get('entries') or []) if isinstance(s, dict)]


def _person(ctx) -> int:
    if ctx.actor.kind in ('user', 'staff') and ctx.actor.user_id:
        return ctx.actor.user_id
    raise Refused(400, 'clock_needs_person', 'A clock belongs to a person: sign in to keep time.', {})


def _is_running(span: dict) -> bool:
    return bool(span.get('dt_in')) and not span.get('dt_out')


def running(contact_id: int) -> List[dict]:
    """The person's running clocks, oldest first, each with the action it is on."""
    from apps.core.models import Action
    out = []
    for action in Action.objects.filter(config__times__entries__contains=[{'who': contact_id}]):
        bill = (action.config or {}).get('billable')
        for span in entries_of(action):
            if span.get('who') == contact_id and _is_running(span):
                out.append({'action_id': action.pk, 'ida': action.ida, 'action': action_name(action),
                            'id': span.get('id'), 'dt_in': span['dt_in'], 'reason': span.get('reason') or '',
                            'order': (bill or {}).get('ida') or '', 'company': (bill or {}).get('company') or ''})
    return sorted(out, key=lambda r: r['dt_in'])


def _write(action, entries: List[dict]) -> dict:
    """The action's spans and their totals."""
    elapsed = active = 0
    for span in entries:
        ms = span.get('elapsed_ms') or 0
        share = span.get('percent_active')
        elapsed += ms
        active += round(ms * (100 if share is None else share) / 100)
    times = {'entries': entries, 'total_elapsed_ms': elapsed, 'total_active_ms': active}
    action.config = {**(action.config if isinstance(action.config, dict) else {}), 'times': times}
    type(action).objects.filter(pk=action.pk).update(
        config=action.config, version=F('version') + 1, dt_modified=now_ms())
    return times


def _moment(value, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise Refused(400, 'clock_time', f'{name} is a moment: UTC epoch milliseconds.', {'field': name, 'value': value})
    if value > now_ms() + SLACK_MS:
        raise Refused(400, 'clock_future', 'Time is recorded after it is worked: that moment has not come yet.',
                      {'field': name, 'value': value})
    return int(value)


def _close(action, span: dict, dt_out: int) -> None:
    """End a span, refusing what cannot be a piece of work."""
    ms = dt_out - span['dt_in']
    if ms < 0:
        raise Refused(400, 'clock_order', 'The stop is before the start.', {'dt_in': span['dt_in'], 'dt_out': dt_out})
    if ms > LONGEST_MS:
        raise Refused(409, 'clock_too_long', f'The clock on "{action_name(action)}" would hold {ms / HOUR_MS:.0f} '
                      'hours. Enter when the work really stopped.',
                      {'action_id': action.pk, 'id': span.get('id'), 'dt_in': span['dt_in']})
    span['dt_out'], span['elapsed_ms'] = dt_out, ms


def _find(ctx, span_id, me: int) -> dict:
    from apps.core.services import access
    span = next((s for s in entries_of(ctx.obj) if span_id and str(s.get('id')) == str(span_id)), None)
    if span is None:
        raise Refused(404, 'clock_not_found', 'That piece of time is not on this action.', {'id': span_id})
    if span.get('who') != me and not access.is_admin(ctx.actor):
        raise Refused(403, 'clock_not_yours', 'That time is another person\'s. They or an admin can change it.',
                      {'id': span_id})
    return span


def _not_on_a_sheet(span: dict) -> None:
    if isinstance(span.get('linked'), dict):
        raise Refused(409, 'clock_on_sheet', 'This time is accounted for on a week sheet. Take it back on My Week '
                      'first, then change it.', {'id': span.get('id'), 'time_sheet': span['linked'].get('time_sheet')})


def _answer(ctx, entries: List[dict], me: int, said: str, **more) -> Dict[str, Any]:
    times = _write(ctx.obj, entries)
    return {'id': ctx.obj.pk, 'times': times, 'running': running(me), 'process_note': said, **more}


def clock_in(ctx) -> Dict[str, Any]:
    """Start the person's clock on this action."""
    from apps.core.models import Action
    me, data = _person(ctx), ctx.data or {}
    choice = data.get('running')
    if choice not in (None, 'stop', 'keep'):
        raise Refused(400, 'clock_choice', 'running is "stop" or "keep".', {'running': choice})
    others = running(me)
    if any(r['action_id'] == ctx.obj.pk for r in others):
        raise Refused(409, 'clock_already_on', 'Your clock is already running on this action.', {'running': others})
    if others and not choice:
        names = ', '.join(f'"{r["action"]}"' for r in others)
        raise Refused(409, 'clock_running', f'You are timing {names}. Stop it, or keep both running?',
                      {'running': others})
    now, stopped = now_ms(), []
    if choice == 'stop':
        for row in others:
            other = Action.objects.select_for_update().get(pk=row['action_id'])
            entries = entries_of(other)
            _close(other, next(s for s in entries if s.get('id') == row['id']), now)
            stopped.append({'action_id': other.pk, 'times': _write(other, entries)})
    span = {'id': uuid.uuid4().hex, 'who': me, 'dt_in': now, 'dt_out': None, 'elapsed_ms': None,
            'percent_active': 100, 'reason': str(data.get('reason') or ''), 'notes': '', 'tags': [], 'issue': None}
    return _answer(ctx, entries_of(ctx.obj) + [span], me, 'action~clock_in', span_id=span['id'],
                   stopped=stopped)


def clock_out(ctx) -> Dict[str, Any]:
    """Stop the person's clock on this action."""
    me, data = _person(ctx), ctx.data or {}
    if data.get('span'):
        span = _find(ctx, data['span'], me)
    else:
        span = next((s for s in entries_of(ctx.obj) if s.get('who') == me and _is_running(s)), None)
    if span is None or not _is_running(span):
        raise Refused(409, 'clock_not_running', 'No clock of yours is running on this action.', {})
    _close(ctx.obj, span, _moment(data['dt_out'], 'dt_out') if data.get('dt_out') else now_ms())
    return _answer(ctx, entries_of(ctx.obj), me, f'action~clock_out: {span["elapsed_ms"] / HOUR_MS:.2f} h',
                   span_id=span['id'])


def clock_change(ctx) -> Dict[str, Any]:
    """Correct a span, or add a past one when none is named."""
    me, data = _person(ctx), ctx.data or {}
    entries = entries_of(ctx.obj)
    if data.get('span'):
        span = _find(ctx, data['span'], me)
    else:
        if not (data.get('dt_in') and data.get('dt_out')):
            raise Refused(400, 'clock_needs_times', 'Say when the work started and stopped.', {})
        span = {'id': uuid.uuid4().hex, 'who': me, 'percent_active': 100, 'reason': '', 'notes': '', 'tags': [],
                'issue': None}
        entries = entries + [span]
    if any(k in data for k in ('dt_in', 'dt_out', 'percent_active')):
        _not_on_a_sheet(span)
        if 'dt_in' in data:
            span['dt_in'] = _moment(data['dt_in'], 'dt_in')
        if data.get('dt_out'):
            _close(ctx.obj, span, _moment(data['dt_out'], 'dt_out'))
        elif span.get('dt_out'):
            _close(ctx.obj, span, span['dt_out'])
        if 'percent_active' in data:
            share = data['percent_active']
            if isinstance(share, bool) or not isinstance(share, (int, float)) or not 0 <= share <= 100:
                raise Refused(400, 'clock_share', 'Percent active is between 0 and 100.', {'percent_active': share})
            span['percent_active'] = int(share)
    for key, kind in SAID.items():
        if key in data:
            value = data[key]
            if value is not None and not isinstance(value, kind):
                raise Refused(400, 'clock_said', f'{key} is not in the form expected.', {'field': key})
            span[key] = value if value is not None else (None if key == 'issue' else kind())
    entries.sort(key=lambda s: s.get('dt_in') or 0)
    return _answer(ctx, entries, me, 'action~clock_change', span_id=span['id'])


def clock_remove(ctx) -> Dict[str, Any]:
    """Take a span off this action."""
    me = _person(ctx)
    span = _find(ctx, (ctx.data or {}).get('span'), me)
    _not_on_a_sheet(span)
    return _answer(ctx, [s for s in entries_of(ctx.obj) if s is not span], me,
                   f'action~clock_remove: {(span.get("elapsed_ms") or 0) / HOUR_MS:.2f} h')


def clocks(ctx) -> Dict[str, Any]:
    """The signed-in person's running clocks. Writes nothing."""
    me = _person(ctx)
    if ctx.obj.pk != me:
        raise Refused(403, 'clock_not_yours', 'Running clocks are shown to the person they belong to.', {})
    return {'id': me, 'running': running(me), 'now': now_ms()}


def _is_person(actor) -> bool:
    return actor.kind in ('user', 'staff') and bool(actor.user_id)


def register() -> None:
    from apps.core.services.verbs import register_command
    for verb, base in (('clock_in', clock_in), ('clock_out', clock_out),
                       ('clock_change', clock_change), ('clock_remove', clock_remove)):
        register_command('action', verb, base)
    # one's own contact, which an employee may not edit; the command refuses any other
    register_command('contact', 'clocks', clocks, admit=_is_person)
