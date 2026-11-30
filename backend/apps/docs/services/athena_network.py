"""The Athena network: what an instance tells WC_HQ about an attack, and what HQ tells back (Bill
approved, 2026-11-29).

Out, switched off until the owner turns it on: when one of the attack rules (review_queue R1-R7)
fires, the instance sends WC_HQ, for each file it fired on, only {sha256, rule, mime_type, day}:
no name, no uploader, no organization, nothing about the instance or its customers. The switch is
the WC_HQ connection Setting's sharing.share_attack_fingerprints (default false). It goes over the
same authenticated path Alice's escalation uses (Authorization: Athena <token>, wchq_speak). Each
file and rule is sent once.

Back: HQ's signed security advisory (security_advisory, Ed25519) in format 2 carries
refused_sha256, fingerprints of files known to be bad. When the owner accepts blocklist updates
(security.accept_blocklist_updates), the verified list is kept, and a file whose sha256 is on it
is refused at upload and by Athena's pass: "known bad, from the Athena network".
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Iterable, Optional, Set

logger = logging.getLogger(__name__)

WCHQ_ATTACK_PATH = '/wcapi/athena/attack_fingerprint/'
KNOWN_BAD_REASON = 'known bad, from the Athena network'
TIMEOUT = 15


def _wchq_config() -> dict:
    from apps.core.models import Setting
    s = Setting.objects.filter(purpose='wc:wchq_connection', is_active=True).first()
    return (s.config or {}) if s and isinstance(s.config, dict) else {}


def sharing_on() -> bool:
    return bool((_wchq_config().get('sharing') or {}).get('share_attack_fingerprints'))


def blocklist_on() -> bool:
    return bool((_wchq_config().get('security') or {}).get('accept_blocklist_updates'))


# ── out ──────────────────────────────────────────────────────────────────

def _fingerprint(doc) -> Optional[str]:
    if doc.checksum:
        return doc.checksum
    from apps.docs.services.document_stamp import stored_sha256
    return stored_sha256(doc)


def report(signs: Iterable[dict], post=None) -> list:
    """Send each (file, rule) not yet sent; returns what was sent. Nothing when the switch is off."""
    if not sharing_on():
        return []
    from apps.docs.models import Document
    from apps.sync.services.connections import WchqMute, wchq_speak
    try:
        url, token = wchq_speak('attack')
    except WchqMute as exc:
        logger.info('athena_network: not sent: %s', exc)
        return []
    if post is None:
        import requests
        post = requests.post
    day = time.strftime('%Y-%m-%d', time.gmtime())
    sent = []
    for sign in signs:
        for doc in Document.objects.filter(pk__in=sign.get('documents') or []):
            config = dict(doc.config or {})
            q = dict(config.get('quarantine') or {})
            if sign['rule'] in (q.get('hq_reported') or []):
                continue
            sha = _fingerprint(doc)
            if not sha:
                continue
            body = {'sha256': sha, 'rule': sign['rule'], 'mime_type': doc.mime_type or '', 'day': day}
            try:
                answer = post(url.rstrip('/') + WCHQ_ATTACK_PATH, json=body,
                              headers={'Authorization': f'Athena {token}'}, timeout=TIMEOUT)
                if getattr(answer, 'status_code', 500) >= 300:
                    logger.info('athena_network: HQ answered %s', getattr(answer, 'status_code', '?'))
                    continue
            except Exception as exc:                      # HQ unreachable: try again next pass
                logger.info('athena_network: HQ not reached: %s', exc)
                return sent
            q['hq_reported'] = (q.get('hq_reported') or []) + [sign['rule']]
            config['quarantine'] = q
            Document.objects.filter(pk=doc.pk).update(config=config)
            sent.append(body)
    return sent


# ── back ─────────────────────────────────────────────────────────────────

def _store() -> Path:
    from django.conf import settings
    return Path(settings.DATA_DIR) / 'athena' / 'known_bad.json'


def keep(advisory: dict) -> int:
    """Keep a verified format-2 advisory's refused_sha256 when the owner accepts blocklist updates."""
    fingerprints = advisory.get('refused_sha256') if isinstance(advisory, dict) else None
    if not blocklist_on() or not isinstance(fingerprints, list):
        return 0
    path = _store()
    path.parent.mkdir(parents=True, exist_ok=True)
    clean = sorted({f.lower() for f in fingerprints if isinstance(f, str) and len(f) == 64})
    path.write_text(json.dumps({'issued': advisory.get('issued'), 'refused_sha256': clean}))
    return len(clean)


def known_bad() -> Set[str]:
    if not blocklist_on():
        return set()
    try:
        return set(json.loads(_store().read_text()).get('refused_sha256') or [])
    except (OSError, ValueError):
        return set()


def is_known_bad(sha256: Optional[str]) -> bool:
    return bool(sha256) and sha256.lower() in known_bad()
