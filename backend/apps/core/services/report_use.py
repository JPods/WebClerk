"""The record of every report run for a person (Bill, 2026-11-29).

Bill: "I think we should log every report printed, when, by who... I also think it might be good
to add a stack for 20 or so uses with .metadata.used[{id, ida, who, when, how many records,...}]
Perhaps we allow the users to set a report.config.log.count".

Two records, written together by record():

- The Log (Log.write, the one writer), one entry per run: purpose 'report_use', action 'printed'
  or 'failed', who (the login's own id and name, never a name the client sends), when, the
  report's id and ida, the model, how many records, the output kind, and what was asked for (the
  filters, and the record ids capped at IDS_KEPT). No record contents. A failed run says why.
- The report's own stack, metadata.used: newest first, each {id?, ida?, who, when, count, model,
  output}. id and ida name the record it was printed for when it is one record; a list carries
  only its count. config.log.count entries are kept (default DEFAULT_KEPT, at most MAX_KEPT; 0
  keeps none). A failed run is not stacked.

The stack is a figure the server keeps, as a campaign's tally is: written under the report's row
lock (two prints at once both land) with a plain update and no version bump (an open form does
not conflict), and no one's save changes it (ReportBehaviour puts the stored value back and says
"Not saved"). metadata.flow keeps the running use count Alice coaches from.

Which runs count (the paths that hand output to a person):
- GET /wcapi/report/run/ — a report rendered as PDF or HTML (not with sample=true: sample data
  is not records);
- _manage render_report, execute_report, export_report;
- _manage log_report_print — a document printed in the browser (TransactionPrint, UniversalPrint),
  which the server never renders; the browser says what it printed, the login says who.
Parade previews render sample data and are not counted.
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, Optional

logger = logging.getLogger(__name__)

PURPOSE = 'report_use'
DEFAULT_KEPT = 20
MAX_KEPT = 200
IDS_KEPT = 50
FILTERS_CHARS = 500


def kept(report) -> int:
    """How many uses this report keeps on its stack: config.log.count, default 20, 0..200."""
    config = report.config if isinstance(getattr(report, 'config', None), dict) else {}
    raw = (config.get('log') or {}).get('count') if isinstance(config.get('log'), dict) else None
    if raw is None:
        return DEFAULT_KEPT
    try:
        return max(0, min(int(raw), MAX_KEPT))
    except (TypeError, ValueError):
        return DEFAULT_KEPT


def count_refusal(value) -> Optional[str]:
    """Why config.log.count cannot be this; None when it can."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        return (f'config.log.count is how many recent uses the report keeps: a whole number from 0 '
                f'to {MAX_KEPT}, not {value!r}.')
    if value < 0 or value > MAX_KEPT:
        return (f'config.log.count keeps 0 to {MAX_KEPT} recent uses; {value} is outside that. '
                f'Every use is in the Log whatever this is: set fewer here and read the Log for more.')
    return None


def who(user) -> Dict[str, Any]:
    """The login's own identity, never a name the client sent."""
    if user is None:
        return {'id': None, 'name': ''}
    name = ' '.join(filter(None, [getattr(user, 'name_first', '') or '', getattr(user, 'name_last', '') or '']))
    return {'id': getattr(user, 'pk', None), 'name': name or getattr(user, 'email', '') or ''}


def _ida_of(model: str, record_id) -> str:
    try:
        from apps.core.services.door import resolve_model
        model_cls, _key, _norm = resolve_model(model)
        return model_cls._base_manager.filter(pk=record_id).values_list('ida', flat=True).first() or ''
    except Exception:  # noqa: BLE001 — a model without ida prints without one
        return ''


def record(report, user, *, output: str, model: str = '', count: int = 0,
           ids: Iterable = (), filters: Any = None, ok: bool = True, reason: str = '',
           key: str = '') -> None:
    """One run: a Log entry always; on the report's stack when it succeeded. Never raises into
    the report: a run is not refused for its own record."""
    try:
        _record(report, user, output=output, model=model, count=count, ids=list(ids or ()),
                filters=filters, ok=ok, reason=reason, key=key)
    except Exception:  # noqa: BLE001
        logger.exception('report_use: could not record a %s run of %s', output,
                         getattr(report, 'pk', key))


def _record(report, user, *, output, model, count, ids, filters, ok, reason, key):
    from apps.core.models.log import Log
    now = int(time.time() * 1000)
    person = who(user)
    ids = [i for i in ids if i is not None]
    one = ids[0] if count == 1 and len(ids) == 1 else None
    details = {
        'report_id': getattr(report, 'pk', None), 'report_ida': getattr(report, 'ida', '') or '',
        'report': getattr(report, 'name', '') or key, 'who': person, 'when': now,
        'model': model, 'count': count, 'output': output,
        'ids': ids[:IDS_KEPT], 'ids_total': len(ids),
    }
    if filters:
        text = filters if isinstance(filters, str) else json.dumps(filters, default=str, sort_keys=True)
        details['filters'] = text[:FILTERS_CHARS]
    if not ok:
        details['reason'] = (reason or 'failed')[:FILTERS_CHARS]
    Log.write(PURPOSE, 'printed' if ok else 'failed', user=user, model_name='report',
              record_id=getattr(report, 'pk', None), name=details['report'], details=details)
    if ok and report is not None and getattr(report, 'pk', None):
        entry = {'who': person, 'when': now, 'count': count, 'model': model, 'output': output}
        if one is not None:
            entry.update(id=one, ida=_ida_of(model, one))
        _push(type(report), report.pk, entry, now)


def _push(model_cls, pk, entry: dict, now: int) -> None:
    """Prepend under the row lock, trim to the report's count, and keep the running use count;
    a plain update, no version bump."""
    from django.db import transaction
    with transaction.atomic():
        row = model_cls._base_manager.select_for_update().filter(pk=pk).first()
        if row is None:
            return
        metadata = dict(row.metadata) if isinstance(row.metadata, dict) else {}
        limit = kept(row)
        stack = [e for e in (metadata.get('used') or []) if isinstance(e, dict)]
        metadata['used'] = ([entry] + stack)[:limit] if limit else []
        # The running figures Alice's report coach reads (ai_assistant/services/report_coach.py).
        flow = dict(metadata.get('flow') or {}) if isinstance(metadata.get('flow'), dict) else {}
        when = datetime.fromtimestamp(now / 1000, tz=timezone.utc).isoformat()
        flow['use_count'] = int(flow.get('use_count') or 0) + 1
        flow['last_used_utc'] = when
        flow.setdefault('first_used_utc', when)
        user_id = (entry.get('who') or {}).get('id')
        used_by = [u for u in (flow.get('used_by') or []) if u != user_id]
        flow['used_by'] = (used_by + ([user_id] if user_id else []))[-20:]
        metadata['flow'] = flow
        model_cls._base_manager.filter(pk=pk).update(metadata=metadata)


def report_named(name: str, model: str = ''):
    """The Report a run used, by name (and model, as render_report finds it); None if none."""
    from django.db.models import Q
    from apps.core.models import Report
    qs = Report.objects.filter(name=name, is_active=True)
    if model:
        qs = qs.filter(Q(target_model=model) | Q(target_model='system') | Q(target_model=''))
    return qs.first()
