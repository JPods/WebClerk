"""Documents waiting for Athena's review: one open Action from Alice (Bill, 2026-11-29; A5).

Alice, daily, counts the documents waiting for Athena's review and how long the oldest has waited,
and keeps ONE open Action to the system administrator with those figures (the flagged_delete
pattern: updated each day, never a second one, closed when nothing waits). The held-documents page
shows the same count, from the same function.

Waiting means what Athena's pass takes (athena_pass.waiting + waiting_legacy): held after the upload
checks, cleared without a stamp, a stamp that failed, or a stored file written before quarantine.
A file still waiting for its virus scan is counted apart: it is not yet hers to review.

The same Action lists the files that were not accepted (Bill approved, 2026-11-29): refused by the
upload checks (failed), rejected by Athena, or whose stamp failed and has not been re-cleared; each
with its name, the record it hangs on, who uploaded it, when, and the reason. A file leaves the list
when the admin deletes it. Athena's pass hands Alice the facts (unaccepted, attack_signs); Alice
writes the Action.

Attack signs are code, not judgment: rules R1 to R7 below, thresholds in ATTACK_THRESHOLDS. Any one
that fires makes the Action priority 1 and names the rule.
"""
from __future__ import annotations

import logging
import time
from typing import Optional

logger = logging.getLogger(__name__)

PURPOSE = 'documents_waiting_review'

#: The attack rules' thresholds, in one place (Bill approved R1 to R7 and these, 2026-11-29).
ATTACK_THRESHOLDS = {
    'window_hours': 24,             # R5, R6, R7b look back this far
    'R5_refusals_per_login': 3,     # refusals from one login inside the window
    'R6_refusals_per_org': 5,       # refusals from the logins of one customer or vendor
    'R7_bad_signatures': 3,         # bad signatures inside the window, when not every stamp failed
}
RULES = {
    'R1': 'a virus scanner hit',
    'R2': 'script hidden in a PDF (/JS, /JavaScript, /Launch or /EmbeddedFile)',
    'R3': 'a file disguised as another type (bytes, name or declared type disagree; a macro file under a plain name)',
    'R4': 'a program or script uploaded as a document',
    'R5': 'repeated refusals from one login',
    'R6': 'repeated refusals from one organization',
    'R7': 'a stamped file changed on disk, or stamps failing that a key change does not explain',
}
#: The exact phrases the checks write (document_sanitizer, athena_review); the rules read them.
_PDF_SCRIPT = ('hides active content in a compressed stream', 'the PDF carries active content')
_DISGUISE = ('but its bytes are not that', 'but holds ', 'the file is named .', 'says it is an Office document')
_MACRO = ('carries macros (vbaProject)', 'declares macro-enabled content')
UNACCEPTED_STATUSES = ('failed', 'rejected')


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


def _reason_text(q: dict) -> str:
    return ' '.join(str(x) for x in ([q.get('reason') or ''] + list(q.get('threats_found') or [])))


def _uploader(doc, q: dict):
    """Who sent the file: the upload's record of it, else the record's own history."""
    return q.get('uploaded_by') or (((doc.metadata or {}).get('history') or {}).get('created') or {}).get('contact_id') or None


def _when(doc, q: dict) -> int:
    return int(q.get('rejected_at') or ((q.get('stamp_failures') or [{}])[-1].get('at') or 0)
               or doc.dt_modified or doc.dt_created or 0)


def unaccepted() -> list:
    """The files not accepted, still on file: [{id, name, record, uploaded_by, when, reason, status}]."""
    from apps.docs.models import Document
    out = []
    rows = Document.objects.filter(config__has_key='quarantine').order_by('-pk')
    for doc in rows:
        q = (doc.config or {}).get('quarantine') or {}
        stamp_failed = q.get('stamp_failed') and not q.get('athena_cleared')
        if q.get('status') not in UNACCEPTED_STATUSES and not stamp_failed:
            continue
        out.append({'id': doc.pk, 'name': doc.name or '', 'record': {'model': doc.target_model, 'id': doc.record_id},
                    'uploaded_by': _uploader(doc, q), 'when': _when(doc, q),
                    'reason': q.get('reason') or '', 'status': 'stamp_failed' if stamp_failed else q.get('status')})
    return out


def _org_of(contact_id):
    from apps.core.models import Contact
    c = Contact.objects.filter(pk=contact_id).only('customer_id', 'vendor_id').first() if contact_id else None
    if c is None:
        return None
    return ('customer', c.customer_id) if c.customer_id else (('vendor', c.vendor_id) if c.vendor_id else None)


def attack_signs(now_ms: Optional[int] = None) -> list:
    """The rules that fire now: [{rule, says, documents}]. Plain code over the recorded facts."""
    from apps.docs.models import Document
    from apps.docs.services.athena_review import MACRO_EXTENSIONS
    from apps.docs.services.document_sanitizer import EXECUTABLE_STARTS
    now_ms = now_ms or int(time.time() * 1000)
    since = now_ms - ATTACK_THRESHOLDS['window_hours'] * 3_600_000
    fired = {}

    def fire(rule, doc_id):
        fired.setdefault(rule, set()).add(doc_id)

    executables = tuple(f'the file is a {what}' for _start, what in EXECUTABLE_STARTS)
    per_login, per_org, bad_sigs, stamped = {}, {}, [], 0
    for doc in Document.objects.filter(config__has_key='quarantine'):
        q = (doc.config or {}).get('quarantine') or {}
        if q.get('stamp'):
            stamped += 1
        for failure in q.get('stamp_failures') or []:
            if failure.get('code') == 'bytes_changed':
                fire('R7', doc.pk)                                    # R7a: one is enough
            elif failure.get('code') == 'bad_signature' and (failure.get('at') or 0) >= since:
                bad_sigs.append(doc.pk)
        if q.get('status') not in UNACCEPTED_STATUSES:
            continue
        text = _reason_text(q)
        if q.get('virus_scan') == 'infected' or ((doc.metadata or {}).get('virus') or {}).get('status') == 'infected':
            fire('R1', doc.pk)
        if any(p in text for p in _PDF_SCRIPT):
            fire('R2', doc.pk)
        if any(p in text for p in _DISGUISE) or (any(p in text for p in _MACRO)
                                                 and not (doc.name or '').lower().endswith(MACRO_EXTENSIONS)):
            fire('R3', doc.pk)
        if any(p in text for p in executables):
            fire('R4', doc.pk)
        if _when(doc, q) >= since:
            who = _uploader(doc, q)
            if who:
                per_login.setdefault(who, []).append(doc.pk)
                org = _org_of(who)
                if org:
                    per_org.setdefault(org, []).append(doc.pk)
    for ids in per_login.values():
        if len(ids) >= ATTACK_THRESHOLDS['R5_refusals_per_login']:
            for i in ids:
                fire('R5', i)
    for ids in per_org.values():
        if len(ids) >= ATTACK_THRESHOLDS['R6_refusals_per_org']:
            for i in ids:
                fire('R6', i)
    # R7b: bad signatures that a key rotation does not explain (a rotation fails every stamp at once).
    if len(set(bad_sigs)) >= ATTACK_THRESHOLDS['R7_bad_signatures'] and stamped:   # some stamps still hold
        for i in bad_sigs:
            fire('R7', i)
    return [{'rule': r, 'says': RULES[r], 'documents': sorted(ids)} for r, ids in sorted(fired.items())]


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
    refused = unaccepted()
    signs = attack_signs()
    action = _open_action()
    if not found['waiting'] and not refused:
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
    title = (f'{n} document(s) waiting for review, oldest {age}' if n else 'No document waits for review')
    if refused:
        title += f'; {len(refused)} not accepted'
    if signs:
        title = 'Attack signs (' + ', '.join(s['rule'] for s in signs) + '): ' + title
    body = (f"{n} document(s) wait for Athena's review; the oldest has waited {age}. Athena's pass runs "
            f"every 15 minutes; a queue that does not shrink means the pass is not running or cannot "
            f"clear them. The list and why each is held: /held-documents." if n
            else "Nothing waits for Athena's review.")
    if athena_login() is None:
        body += ' This installation has no Athena login, so nothing is reviewed and every file stays held.'
    if found['waiting_for_scan']:
        body += f" {found['waiting_for_scan']} more wait for a virus scan before she can review them."
    if signs:
        body = ('ATTACK SIGNS: ' + '; '.join(f"{s['rule']} {s['says']} (documents {', '.join(map(str, s['documents']))})"
                                              for s in signs) + '.\n\n' + body)
    if refused:
        lines = '\n'.join(f"- {r['name']} on {r['record']['model'] or 'nothing'} {r['record']['id'] or ''}: "
                          f"uploaded by contact {r['uploaded_by'] or 'unknown'}, {r['status']}: {r['reason']}"
                          for r in refused[:50])
        body += (f"\n\nNot accepted ({len(refused)}): each stays listed until it is deleted at "
                 f"/held-documents.\n{lines}")
    if action is None:
        action = Action(purpose=PURPOSE, status='open', priority=3, assigned_to=[{'id': admin['id']}],
                        refs={'alice': {'source': PURPOSE}})
    action.action = {'en': title}
    action.description = {'en': body}
    action.priority = 1 if signs else 3
    action.refs = {**(action.refs or {}), 'alice': {'source': PURPOSE, **found, 'unaccepted': len(refused),
                                                    'attack_signs': [s['rule'] for s in signs]}}
    action.save()
    return action.pk
