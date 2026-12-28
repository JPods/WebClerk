"""The clock on an action: it writes time entries (Bill, 2026-12-21, revision 6; Q396, Q398, Q478).

Each piece of clock time is a TimeEntry with ``source`` clock: who, the action, when it began
(``dt_begin``) and stopped (``dt_end``, empty while it runs), and the share of it worked
(``percent_active``). The server stamps the times and works out the hours, so a form opened
before a clock was stopped cannot start it again. The entry's destination comes from the action's
bill-to (``action.config.billable``): the order line it names or the order's only line, else the
bill-to customer. A person's typed hours on My Week are entries of their own (source typed); the
week shows both and people sort them out (Q478).

  action~clock_in      {reason?, running?}   start. With another of the person's clocks running it
                                             is refused and named; ``running`` says what the person
                                             chose: ``stop`` it, or ``keep`` both
  action~clock_out     {span?, dt_out?}      stop the person's clock; ``dt_out`` when it was left on
  action~clock_change  {span?, dt_in, dt_out, percent_active, reason}  correct a piece; with none
                                             named, add a past one
  action~clock_remove  {span}                take a piece off
  contact~clocks       the signed-in person's running clocks on every action; writes nothing

``span`` is the time entry's id. A command's body cannot call it ``id``: the route keeps that for
the record. Hours on an invoice, or applied to an order, are locked by the entry's door; an approved
piece that is changed waits for approval again (Q479).
"""
from __future__ import annotations

import time
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from apps.core.services.door import Actor, Refused

HOUR_MS = 3600000
#: One piece is at most a day: a longer one is a clock somebody forgot.
LONGEST_MS = 24 * HOUR_MS
#: How far a browser's clock may run ahead of the server's before a time is "in the future".
SLACK_MS = 60000
CLOCK = 'clock'


def now_ms() -> int:
    return int(time.time() * 1000)


def action_name(action) -> str:
    """The action's text: action.en, or whichever language it has."""
    text = action.action
    if isinstance(text, dict):
        text = text.get('en') or next((v for v in text.values() if v), '')
    return str(text or f'Action {action.pk}')


def _entries():
    from apps.transactions.models import TimeEntry
    return TimeEntry.objects.filter(source=CLOCK)


def shown_bill(action, data: dict) -> Optional[dict]:
    """The bill-to the person sees on the action's screen, sent with a clock command
    (``billable``), checked as the action's save checks it; None when none was sent. A new piece
    takes it before the action is saved (Bill, Q516)."""
    shown = (data or {}).get('billable')
    if shown is None:
        return None
    if not isinstance(shown, dict):
        raise Refused(400, 'clock_billable', 'billable is the action\'s bill-to, as its screen shows it.',
                      {'field': 'billable'})
    from types import SimpleNamespace
    from apps.core.services.behaviours import _bill_to_document
    held = SimpleNamespace(config={'billable': dict(shown)})
    _bill_to_document(held)
    return held.config['billable']


def bill_to(action, shown: Optional[dict] = None) -> Tuple[Optional[dict], Dict[str, Optional[int]]]:
    """(the order the action bills to, the destination its clock time takes): the order line the
    action names, or the order's only line; with neither, the bill-to customer. ({}, {}) when the
    action bills nothing. ``shown`` is the bill-to on the person's screen, ahead of the saved one."""
    bill = shown if shown is not None else (
        (action.config or {}).get('billable') if isinstance(action.config, dict) else None)
    if not (isinstance(bill, dict) and bill.get('is_billable', True)):
        return None, {}
    order = None
    line = bill.get('order_line')
    if bill.get('record_id'):
        order = {'id': bill['record_id'], 'ida': bill.get('ida') or '', 'company': bill.get('company') or ''}
        if not line:
            from apps.transactions.models import OrderLine
            lines = list(OrderLine.objects.filter(order_id=bill['record_id']).values_list('pk', flat=True)[:2])
            line = lines[0] if len(lines) == 1 else None
    if line:
        return order, {'order_line_id': int(line)}
    if bill.get('customer_id'):
        return order, {'customer_id': int(bill['customer_id'])}
    return order, {}


def follow_bill_to(action) -> int:
    """The action's bill-to changed: its clock time not yet on an invoice goes where it now bills;
    billed time never moves (Bill, Q516). Through the entry's door, as the server. How many moved."""
    from apps.transactions.services.time_entry import DESTINATIONS
    _order, where = bill_to(action)
    moved = 0
    for entry in _entries().filter(action_id=action.pk, invoice_line_id__isnull=True, status='open'):
        if all(getattr(entry, f) == where.get(f) for f in DESTINATIONS):
            continue
        _write(entry.pk, {}, {f: (where[f] if where.get(f) else {'mode': 'delete'}) for f in DESTINATIONS})
        moved += 1
    return moved


def row(entry, names: Optional[dict] = None) -> dict:
    """One piece of clock time as the screens show it."""
    who = entry.contact
    return {'id': entry.pk, 'contact_id': entry.contact_id,
            'person': (names or {}).get(entry.contact_id) or getattr(who, 'attention', '') or getattr(who, 'email', ''),
            'dt_begin': entry.dt_begin, 'dt_end': entry.dt_end, 'percent_active': entry.percent_active,
            'hours': float(entry.hours), 'notes': entry.notes, 'is_dismissed': entry.is_dismissed,
            'is_approved': bool(entry.dt_approved), 'is_billed': bool(entry.invoice_line_id),
            'status': entry.status, 'version': entry.version}


def entries_of(action) -> List[dict]:
    """Every person's clock time on this action, oldest first."""
    return [row(e) for e in _entries().filter(action_id=action.pk).select_related('contact').order_by('dt_begin', 'id')]


def running(contact_id: int) -> List[dict]:
    """The person's running clocks, oldest first, each with the action it is on."""
    from apps.core.models import Action
    pieces = list(_entries().filter(contact_id=contact_id, dt_end__isnull=True).order_by('dt_begin', 'id'))
    actions = {a.pk: a for a in Action.objects.filter(pk__in={e.action_id for e in pieces})}
    out = []
    for entry in pieces:
        action = actions.get(entry.action_id)
        if action is None:
            continue
        order, _where = bill_to(action)
        out.append({'action_id': action.pk, 'ida': action.ida, 'action': action_name(action), 'id': entry.pk,
                    'contact_id': entry.contact_id, 'dt_begin': entry.dt_begin, 'notes': entry.notes,
                    'order': (order or {}).get('ida') or '', 'company': (order or {}).get('company') or ''})
    return out


def _person(ctx) -> int:
    if ctx.actor.kind in ('user', 'staff') and ctx.actor.user_id:
        return ctx.actor.user_id
    raise Refused(400, 'clock_needs_person', 'A clock belongs to a person: sign in to keep time.', {})


def _moment(value, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise Refused(400, 'clock_time', f'{name} is a moment: UTC epoch milliseconds.', {'field': name, 'value': value})
    if value > now_ms() + SLACK_MS:
        raise Refused(400, 'clock_future', 'Time is recorded after it is worked: that moment has not come yet.',
                      {'field': name, 'value': value})
    return int(value)


def _fits(action, entry_id, dt_begin: int, dt_end: Optional[int]) -> None:
    """Refuse what cannot be a piece of work."""
    if dt_end is None:
        return
    ms = dt_end - dt_begin
    if ms < 0:
        raise Refused(400, 'clock_order', 'The stop is before the start.', {'dt_in': dt_begin, 'dt_out': dt_end})
    if ms > LONGEST_MS:
        raise Refused(409, 'clock_too_long', f'The clock on "{action_name(action)}" would hold {ms / HOUR_MS:.0f} '
                      'hours. Enter when the work really stopped.',
                      {'action_id': action.pk, 'id': entry_id, 'dt_in': dt_begin})


def _write(entry_id, values: dict, kept: dict):
    """One piece through the entry's door: the server's own act (an employee may not set a clock's
    times by a save), still checked, versioned and locked when billed."""
    from apps.core.services.save import save_record
    data = {'model_name': 'time_entry', **({'id': entry_id} if entry_id else {}), **values}
    return save_record(Actor.system(source='command'), data, server_set=kept or None).obj


def _stop(action, entry, dt_end: int) -> None:
    _fits(action, entry.pk, entry.dt_begin, dt_end)
    _write(entry.pk, {}, {'dt_end': dt_end})


def _find(ctx, span_id, me: int):
    from apps.core.services import access
    try:
        entry = _entries().filter(pk=int(span_id), action_id=ctx.obj.pk).first() if span_id else None
    except (TypeError, ValueError):
        entry = None
    if entry is None:
        raise Refused(404, 'clock_not_found', 'That piece of time is not on this action.', {'id': span_id})
    if entry.contact_id != me and not access.is_admin(ctx.actor):
        raise Refused(403, 'clock_not_yours', 'That time is another person\'s. They or an admin can change it.',
                      {'id': span_id})
    return entry


def _notes(data: dict) -> Optional[str]:
    said = data.get('notes', data.get('reason'))
    if said is not None and not isinstance(said, str):
        raise Refused(400, 'clock_said', 'reason is text.', {'field': 'reason'})
    return said


def _answer(ctx, me: int, said: str, **more) -> Dict[str, Any]:
    return {'id': ctx.obj.pk, 'entries': entries_of(ctx.obj), 'running': running(me), 'process_note': said, **more}


def _new_piece(action, me: int, dt_begin: int, dt_end: Optional[int], notes: str, share: int = 100,
               shown: Optional[dict] = None):
    from apps.transactions.models import TimeEntry
    _fits(action, None, dt_begin, dt_end)
    if TimeEntry.objects.filter(contact_id=me, source=CLOCK, action_id=action.pk, dt_begin=dt_begin).exists():
        raise Refused(409, 'clock_same_start', 'You already have time on this action that starts at that moment.',
                      {'dt_in': dt_begin})
    _order, where = bill_to(action, shown)
    kept = {'source': CLOCK, 'action_id': action.pk, 'contact_id': me, 'percent_active': share, **where,
            **({'dt_end': dt_end} if dt_end is not None else {})}
    return _write(None, {'dt_begin': dt_begin, 'notes': notes}, kept)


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
        for other in others:
            _stop(Action.objects.get(pk=other['action_id']), _entries().get(pk=other['id']), now)
            stopped.append({'action_id': other['action_id'], 'id': other['id']})
    entry = _new_piece(ctx.obj, me, now, None, _notes(data) or '', shown=shown_bill(ctx.obj, data))
    return _answer(ctx, me, 'action~clock_in', span_id=entry.pk, stopped=stopped)


def clock_out(ctx) -> Dict[str, Any]:
    """Stop the person's clock on this action."""
    me, data = _person(ctx), ctx.data or {}
    if data.get('span'):
        entry = _find(ctx, data['span'], me)
    else:
        entry = _entries().filter(contact_id=me, action_id=ctx.obj.pk, dt_end__isnull=True).first()
    if entry is None or entry.dt_end is not None:
        raise Refused(409, 'clock_not_running', 'No clock of yours is running on this action.', {})
    dt_end = _moment(data['dt_out'], 'dt_out') if data.get('dt_out') else now_ms()
    _stop(ctx.obj, entry, dt_end)
    return _answer(ctx, me, f'action~clock_out: {(dt_end - entry.dt_begin) / HOUR_MS:.2f} h', span_id=entry.pk)


def clock_change(ctx) -> Dict[str, Any]:
    """Correct a piece of time, or add a past one when none is named."""
    me, data = _person(ctx), ctx.data or {}
    share = data.get('percent_active')
    if share is not None and (isinstance(share, bool) or not isinstance(share, (int, float)) or not 0 <= share <= 100):
        raise Refused(400, 'clock_share', 'Percent active is between 0 and 100.', {'percent_active': share})
    notes = _notes(data)
    if not data.get('span'):
        if not (data.get('dt_in') and data.get('dt_out')):
            raise Refused(400, 'clock_needs_times', 'Say when the work started and stopped.', {})
        entry = _new_piece(ctx.obj, me, _moment(data['dt_in'], 'dt_in'), _moment(data['dt_out'], 'dt_out'),
                           notes or '', 100 if share is None else int(share), shown_bill(ctx.obj, data))
        return _answer(ctx, me, 'action~clock_change: a past piece added', span_id=entry.pk)
    entry = _find(ctx, data['span'], me)
    begin = _moment(data['dt_in'], 'dt_in') if 'dt_in' in data else entry.dt_begin
    end = _moment(data['dt_out'], 'dt_out') if data.get('dt_out') else entry.dt_end
    _fits(ctx.obj, entry.pk, begin, end)
    values = {**({'dt_begin': begin} if begin != entry.dt_begin else {}),
              **({'notes': notes} if notes is not None else {})}
    kept = {**({'dt_end': end} if end != entry.dt_end else {}),
            **({'percent_active': int(share)} if share is not None else {})}
    if values or kept:
        _write(entry.pk, values, kept)
    return _answer(ctx, me, 'action~clock_change', span_id=entry.pk)


def clock_remove(ctx) -> Dict[str, Any]:
    """Take a piece of time off this action."""
    from apps.core.services.delete import delete_record
    me = _person(ctx)
    entry = _find(ctx, (ctx.data or {}).get('span'), me)
    if entry.dt_applied and not entry.invoice_line_id:
        raise Refused(409, 'time_applied', 'These hours are applied to their order, so the clock no longer removes '
                      'them. Ask an admin to delete the entry; the order then counts them out.',
                      {'order_line': entry.order_line_id})
    delete_record(Actor.system(source='command'), 'time_entry', entry.pk, visible_only=False)
    return _answer(ctx, me, f'action~clock_remove: {Decimal(entry.hours):.2f} h')


def clocks(ctx) -> Dict[str, Any]:
    """The signed-in person's running clocks. Writes nothing."""
    me = _person(ctx)
    if ctx.obj.pk != me:
        raise Refused(403, 'clock_not_yours', 'Running clocks are shown to the person they belong to.', {})
    return {'id': me, 'running': running(me), 'now': now_ms()}


def _is_person(actor) -> bool:
    return actor.kind in ('user', 'staff') and bool(actor.user_id)


def register() -> None:
    from apps.core.services.verbs import Holds, register_command
    # Clock time is time entries. A person's own pieces are theirs to read whole; another person's
    # leave only to a caller who could read that entry, through their role's view list. Everyone's
    # name, hours and notes on the action went to a rep, who reads no time entry (review change 7).
    pieces = Holds('time_entry', by='id', mine='contact_id',
                   shows={'person': 'contact_id', 'is_approved': 'dt_approved', 'is_billed': 'invoice_line_id'})
    # running(me): the caller's own running clocks, each with the action it is on.
    mine = Holds('time_entry', by='id', mine='contact_id',
                 shows={'action': 'action_id', 'ida': 'action_id', 'order': 'order_line_id', 'company': 'customer_id'})
    stopped = Holds('time_entry', says=('id', 'action_id'))
    for verb, base in (('clock_in', clock_in), ('clock_out', clock_out),
                       ('clock_change', clock_change), ('clock_remove', clock_remove)):
        register_command('action', verb, base, says=('span_id',),
                         holds={'entries': pieces, 'running': mine, 'stopped': stopped}, posts=('time_entry',),
                         refused=Holds('action', holds={'running': mine}))     # the caller's other running clocks
    # one's own contact, which an employee may not edit; the command refuses any other
    register_command('contact', 'clocks', clocks, admit=_is_person, says=('now',), holds={'running': mine})
