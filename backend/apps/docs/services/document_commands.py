"""document~clear and document~reject: Athena's alone (Bill, 2026-11-29: "every document needs to be
cleared through Athena. If it is a one person company, they still need to have documents cleaned
... We should not make a hole.").

Only the installation's Athena login (settings.ATHENA_WC_EMAIL) runs them; every other login, admin
and superuser included, is refused with who clears and what state the document is in. Clear runs
Athena's review itself (athena_review: PDF streams, Office macros, type against the record) and the
upload checks again (document_sanitizer.check_stored, the virus scan included), on the bytes it releases, and
refuses a file that fails it: never a bare stamp. Reject keeps the record and never serves the file.
Both run the command sequence: authorize, lock, hooks before and after, the write, the audit Log.
"""
from __future__ import annotations

import time
from typing import Any, Dict

#: Where a clearance came from; HQ's cleaning service is the later seam (Bill, 2026-11-29).
CLEARED_FROM_LOCAL = 'athena'


def is_athena(actor) -> bool:
    from django.conf import settings
    email = (getattr(settings, 'ATHENA_WC_EMAIL', '') or '').strip().lower()
    user = getattr(actor, 'user', None)
    return bool(email) and bool(user) and (getattr(user, 'email', '') or '').strip().lower() == email


def _refuse_unless_athena(ctx, verb: str) -> None:
    from apps.core.services.door import Refused
    if not is_athena(ctx.actor):
        raise Refused(403, 'athena_only',
                      f'Documents are cleared by Athena, not by a person. This one is '
                      f'{ctx.obj.review_state.replace("_", " ")}; Athena reviews it on her pass.',
                      {'review_state': ctx.obj.review_state, 'verb': f'document~{verb}'})


def clear(ctx) -> Dict[str, Any]:
    """Athena reviews the held document and, if it passes every check, releases it to be served.

    A file that fails a check is refused, with the checks' reasons, and stays held.
    """
    from apps.core.services.door import Refused
    from apps.docs.services import athena_review
    from apps.docs.services.document_sanitizer import athena_clear_document, check_stored
    _refuse_unless_athena(ctx, 'clear')
    doc = ctx.obj
    from apps.docs.services import document_stamp
    q = (doc.config or {}).get('quarantine') or {}
    if q.get('status') == 'cleared' and q.get('athena_cleared') and document_stamp.verify(doc)[0]:
        return {'document_id': doc.pk, 'review_state': doc.review_state, 'already': True}
    if not q.get('sanitized'):
        raise Refused(409, 'not_sanitized', 'The upload checks have not passed yet; Athena reviews '
                      'only what they passed.', {'review_state': doc.review_state})
    result = athena_review.review(doc)
    if not result.ok:
        raise Refused(409, 'review_failed', 'Athena did not clear it: ' + '; '.join(result.reasons),
                      {'reasons': result.reasons, 'checks': result.checks})
    # The upload checks again, on the bytes she releases: the mark that they passed is a leaf in the
    # record, and what the record says is not what the file holds.
    verdict, findings, _, _ = check_stored(doc)
    if verdict == 'fail':
        reasons = findings[-1:] or ['refused by the checks']
        raise Refused(409, 'review_failed', 'Athena did not clear it: ' + reasons[0],
                      {'reasons': reasons, 'checks': result.checks})
    if verdict != 'pass':
        raise Refused(409, 'check_not_run', 'Athena did not clear it: no check for this type of file could run ('
                      + '; '.join(findings) + '). It stays held, and she tries again on her next pass.',
                      {'review_state': doc.review_state})
    if not (q.get('status') == 'cleared' and q.get('athena_cleared')):
        athena_clear_document(doc, reviewer_id=ctx.actor.user_id or 0)
    # Her stamp on the bytes as they now lie (after the move to permanent storage): no stamp, no file.
    stamp = document_stamp.sign(doc, ctx.actor.user_id)
    config = dict(doc.config or {})
    quarantine = {k: v for k, v in config['quarantine'].items() if k != 'stamp_failed'}
    config['quarantine'] = {**quarantine, 'athena_checks': result.checks, 'cleared_from': CLEARED_FROM_LOCAL,
                            'stamp': stamp, 'reason': ''}
    type(doc).objects.filter(pk=doc.pk).update(config=config, checksum=doc.checksum, size_bytes=doc.size_bytes)
    doc.config = config
    return {'document_id': doc.pk, 'review_state': doc.review_state, 'checks': result.checks}


def reject(ctx) -> Dict[str, Any]:
    """Athena refuses the document: the record stays, the file is never served, with the reason.

    {reason}.
    """
    from apps.core.services.door import Refused
    _refuse_unless_athena(ctx, 'reject')
    reason = ((ctx.data or {}).get('reason') or '').strip()
    if not reason:
        raise Refused(400, 'reason_required', 'Say why the document is rejected: "reason".')
    doc = ctx.obj
    config = dict(doc.config or {})
    q = dict(config.get('quarantine') or {})
    q.update(status='rejected', reason=reason, athena_cleared=False, rejected_by=ctx.actor.user_id,
             rejected_at=int(time.time() * 1000), cleared_from=CLEARED_FROM_LOCAL)
    config['quarantine'] = q
    type(doc).objects.filter(pk=doc.pk).update(config=config)
    doc.config = config
    return {'document_id': doc.pk, 'review_state': doc.review_state, 'reason': reason}


def register() -> None:
    from apps.core.services.verbs import register_command
    # Athena reviews every held document, whatever its level or scope: she is admitted past the
    # record's role gate for these two verbs only (verbs.register_command admit), as the import
    # approvers are on a bundle. Every other login meets the gate as usual, then the base refuses it.
    unseen = 'Athena reviews every held document, whatever its level or scope'
    register_command('document', 'clear', clear, admit=is_athena, unseen=unseen, says=('document_id', 'already', 'review_state'),
                     shows={'checks': 'config.checkpoints'})
    register_command('document', 'reject', reject, admit=is_athena, unseen=unseen, says=('document_id', 'reason', 'review_state'))
