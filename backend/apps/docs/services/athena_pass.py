"""Athena's pass over held documents (Bill, 2026-11-29: every document is cleared through Athena; no
person clears one).

Each document the upload checks passed and that waits for review is put to document~clear as the
installation's Athena login: it clears if her review passes, and is rejected with her reasons if it
does not. A document still waiting for the upload checks (a virus scan that could not run) is left
for them. A document the pass cannot finish (an error, not a refusal) is listed under 'failed' with the
error and logged; it stays held and is tried again next time, and the rest go on. With no Athena login on the installation, nothing is reviewed and every file stays held:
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
    from apps.docs.services.document_stamp import has_stamp
    candidates = (Document.objects.filter(config__quarantine__sanitized=True)
                  .exclude(config__quarantine__status__in=['rejected', 'failed']).order_by('pk'))
    # Held, released without her, or cleared before stamps existed (no stamp): all hers to review.
    return [d for d in candidates if not ((d.config or {}).get('quarantine', {}).get('athena_cleared')
                                          and has_stamp(d))]


def waiting_legacy():
    """Documents written before quarantine that hold a stored file: hers to check and review in place."""
    from apps.docs.models import Document
    from apps.docs.services.document_stamp import FILE, file_kind
    return [d for d in Document.objects.exclude(config__has_key='quarantine').order_by('pk') if file_kind(d) == FILE]


def admit_legacy(doc) -> str:
    """Run the upload checks on a legacy document's file where it lies (never moved), and give it the
    quarantine record those checks write. Returns the status: sanitized, pending or failed."""
    import os
    import tempfile
    from apps.docs.services.document_sanitizer import check_file, default_quarantine
    from apps.docs.views.upload_view import _decode_inline_content, document_file
    path = document_file(doc)
    temp = None
    if not (path and os.path.exists(path)):
        content = _decode_inline_content(doc)
        handle, temp = tempfile.mkstemp()
        with os.fdopen(handle, 'wb') as f:
            f.write(content or b'')
        path = temp
    try:
        verdict, findings, actions, scan = check_file(path, (doc.mime_type or '').lower())
    finally:
        if temp:
            os.unlink(temp)
    q = {**default_quarantine(), 'threats_found': findings, 'actions_taken': actions, 'virus_scan': scan,
         'legacy': True}
    if verdict == 'fail':
        q.update(status='failed', reason=findings[-1] if findings else 'refused by the checks')
    elif verdict == 'unchecked':
        q.update(status='pending', reason='waiting for a virus scan: no check for this type of file could run')
    else:
        q.update(status='sanitized', sanitized=True)
    config = dict(doc.config or {})
    config['quarantine'] = q
    type(doc).objects.filter(pk=doc.pk).update(config=config)
    doc.config = config
    return q['status']


def _failed(out: Dict[str, Any], doc, error: Exception) -> None:
    """Record a document the pass could not finish: in the result and, with the traceback, in the log."""
    out['failed'].append({'id': doc.pk, 'name': doc.name, 'error': f'{type(error).__name__}: {error}'})
    logger.error('athena_pass: document %s could not be reviewed', doc.pk, exc_info=error)


def run(apply: bool = True, limit: Optional[int] = None) -> Dict[str, Any]:
    """Review each waiting document. Returns what happened, per document."""
    from apps.core.services.door import Actor, Refused
    from apps.core.services.verbs import run_command
    docs = list(waiting()[:limit] if limit else waiting())
    athena = athena_login()
    out: Dict[str, Any] = {'athena': bool(athena), 'waiting': len(docs), 'cleared': [], 'rejected': [],
                           'left': [], 'failed': []}
    if athena is None:
        out['note'] = 'No Athena login on this installation: files stay held until one exists.'
        return out
    actor = Actor(user=athena, kind='user', source='athena_pass')
    legacy = waiting_legacy()
    out['waiting'] += len(legacy)
    out['legacy'] = len(legacy)
    for doc in legacy:
        if not apply:
            out['left'].append({'id': doc.pk, 'name': doc.name, 'why': 'written before quarantine: would be '
                                'checked and reviewed in place'})
            continue
        try:
            status = admit_legacy(doc)
        except Exception as error:  # one bad document never stops the rest
            _failed(out, doc, error)
            continue
        if status == 'sanitized':
            docs.append(doc)
        else:
            out['left'].append({'id': doc.pk, 'name': doc.name, 'why': doc.config['quarantine'].get('reason', '')})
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
        except Exception as error:  # one bad document never stops the rest
            _failed(out, doc, error)
    if apply and (out['cleared'] or out['rejected']):
        logger.info('athena_pass: cleared %d, rejected %d', len(out['cleared']), len(out['rejected']))
    return out
