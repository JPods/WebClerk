"""Documents waiting for Athena's review: one open Action from Alice (Bill, 2026-11-29; A5).

Alice, daily, counts the documents waiting for Athena's review and how long the oldest has waited,
and keeps ONE open Action to the system administrator with those figures (the flagged_delete
pattern: updated each day, never a second one, closed when nothing waits). The held-documents page
shows the same count, from the same function.

Waiting means what Athena's pass takes (athena_pass.waiting + waiting_legacy): held after the upload
checks, cleared without a stamp, a stamp that failed, or a stored file written before quarantine.
A file still waiting for its virus scan is counted apart: it is not yet hers to review.
"""
from __future__ import annotations

import logging
import time
from typing import Optional

logger = logging.getLogger(__name__)

PURPOSE = 'documents_waiting_review'


def summary(now_ms: Optional[int] = None) -> dict:
    """{waiting, oldest_ms (dt_created of the oldest), oldest_hours, waiting_for_scan}."""
    from apps.docs.models import Document
    from apps.docs.services.athena_pass import waiting, waiting_legacy
    docs = list(waiting()) + list(waiting_legacy())
    now_ms = now_ms or int(time.time() * 1000)
    created = [d.dt_created for d in docs if d.dt_created]
    oldest = min(created) if created else None
    return {'waiting': len(docs), 'oldest_ms': oldest,
            'oldest_hours': round((now_ms - oldest) / 3_600_000, 1) if oldest else None,
            'waiting_for_scan': Document.objects.filter(config__quarantine__status='pending').count()}


def _age(hours: float) -> str:
    return f'{hours:.0f} hour(s)' if hours < 48 else f'{hours / 24:.0f} day(s)'


def _open_action():
    from apps.core.models import Action
    from apps.core.services.access import PORTAL_CLOSED_ACTION_STATUSES
    return (Action.objects.filter(purpose=PURPOSE).exclude(status__in=PORTAL_CLOSED_ACTION_STATUSES)
            .order_by('-id').first())


def tell_admin() -> Optional[int]:
    """Alice's daily look: the one open Action made, updated or closed. Returns its id, or None."""
    from apps.core.models import Action
    from apps.core.services import select_lists, system_admin
    from apps.docs.services.athena_pass import athena_login
    found = summary()
    action = _open_action()
    if not found['waiting']:
        if action is not None:
            action.status = 'complete'
            action.save()
        return None
    admin = system_admin.current()
    if admin is None:
        logger.warning('review_queue: %d document(s) waiting and no system administrator', found['waiting'])
        return None
    if select_lists.unlisted('action', {'purpose': PURPOSE}):
        select_lists.add_value('action', 'purpose', PURPOSE, label='Documents waiting for review')
    n, age = found['waiting'], _age(found['oldest_hours'] or 0)
    body = (f"{n} document(s) wait for Athena's review; the oldest has waited {age}. Athena's pass runs "
            f"every 15 minutes; a queue that does not shrink means the pass is not running or cannot "
            f"clear them. The list and why each is held: /held-documents.")
    if athena_login() is None:
        body += ' This installation has no Athena login, so nothing is reviewed and every file stays held.'
    if found['waiting_for_scan']:
        body += f" {found['waiting_for_scan']} more wait for a virus scan before she can review them."
    if action is None:
        action = Action(purpose=PURPOSE, status='planned', priority=3, assigned_to=[{'id': admin['id']}],
                        refs={'alice': {'source': PURPOSE}})
    action.action = {'en': f'{n} document(s) waiting for review, oldest {age}'}
    action.description = {'en': body}
    action.refs = {**(action.refs or {}), 'alice': {'source': PURPOSE, **found}}
    action.save()
    return action.pk
