"""Athena's pass over held documents (Bill, 2026-11-29: every document is cleared through Athena; no
person clears one).

Each document the upload checks passed and that waits for review is put to document~clear as the
installation's Athena login: it clears if her review passes, and is rejected with her reasons if it
does not. A document still waiting for the upload checks (a virus scan that could not run) is left
for them. With no Athena login on the installation, nothing is reviewed and every file stays held:
that is the intended behaviour, not a fault; the held list says so.

The scheduled task (apps.ai_assistant.tasks.athena_document_pass_task) and
`manage.py athena_pass` run this one function.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


def athena_login():
    """The installation's Athena login (settings.ATHENA_WC_EMAIL), or None."""
    from django.conf import settings
    from apps.core.models import Contact
    email = (getattr(settings, 'ATHENA_WC_EMAIL', '') or '').strip()
    if not email:
        return None
    return Contact.objects.filter(email__iexact=email, is_active=True).first()


def waiting():
    """Documents the upload checks passed that Athena has not cleared: held ones, and any released
    without her under the old switch (Bill, 2026-11-29: those are reviewed by the same pass)."""
    from apps.docs.models import Document
    return (Document.objects.filter(config__quarantine__sanitized=True)
            .exclude(config__quarantine__athena_cleared=True)
            .exclude(config__quarantine__status__in=['rejected', 'failed']).order_by('pk'))


def run(apply: bool = True, limit: Optional[int] = None) -> Dict[str, Any]:
    """Review each waiting document. Returns what happened, per document."""
    from apps.core.services.door import Actor, Refused
    from apps.core.services.verbs import run_command
    docs = list(waiting()[:limit] if limit else waiting())
    athena = athena_login()
    out: Dict[str, Any] = {'athena': bool(athena), 'waiting': len(docs), 'cleared': [], 'rejected': [],
                           'left': []}
    if athena is None:
        out['note'] = 'No Athena login on this installation: files stay held until one exists.'
        return out
    actor = Actor(user=athena, kind='user', source='athena_pass')
    for doc in docs:
        if not apply:
            from apps.docs.services import athena_review
            result = athena_review.review(doc)
            (out['cleared'] if result.ok else out['rejected']).append(
                {'id': doc.pk, 'name': doc.name, 'reasons': result.reasons})
            continue
        try:
            run_command(actor, 'clear', 'document', doc.pk, {})
            out['cleared'].append({'id': doc.pk, 'name': doc.name})
        except Refused as refused:
            if refused.code == 'review_failed':
                reasons = (refused.details or {}).get('reasons') if isinstance(refused.details, dict) else None
                reason = '; '.join(reasons or [refused.message])
                run_command(actor, 'reject', 'document', doc.pk, {'reason': reason})
                out['rejected'].append({'id': doc.pk, 'name': doc.name, 'reasons': reasons or [refused.message]})
            else:
                out['left'].append({'id': doc.pk, 'name': doc.name, 'why': refused.message})
    if apply and (out['cleared'] or out['rejected']):
        logger.info('athena_pass: cleared %d, rejected %d', len(out['cleared']), len(out['rejected']))
    return out
