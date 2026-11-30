"""Athena's stamp on a cleared document (Bill, 2026-11-29): no stamp, no file.

At clearance Athena signs what she cleared: {issuer, alg, document_id, sha256 of the stored bytes,
cleared_by, when, sig}. It lives in config.quarantine.stamp, which no save can write (save
.SERVER_KEPT_LEAVES). Before a file is served the download view verifies it: the signature must be
hers, and the bytes on disk must still hash to what she signed.

What it protects against: a file that reached the disk another way than through Athena's review,
and a file swapped or altered after clearance. What it does not: someone who can read SECRET_KEY
(the local key derives from it) can forge a stamp. Rotating SECRET_KEY invalidates every stamp: each
file is then held until Athena's pass re-stamps it, and the held list says that is why.

Issuers: 'athena' (this installation) signs HMAC-SHA256 with a key derived from SECRET_KEY, as
local hook tokens are (report_hooks.expected_token), never leaving the box. 'wchq' will be a
public-key signature (Ed25519, as the security advisory is), so an instance verifies HQ's stamp
without holding a secret that could forge one; it is refused until built, never passed.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import time
from typing import Optional, Tuple

ISSUER_ATHENA = 'athena'
ISSUER_WCHQ = 'wchq'
ALG_HMAC = 'hmac-sha256'
#: Why a stamp failed, in plain words (the held list and the download refusal say them).
REASONS = {
    'no_stamp': "Athena has not stamped this file yet; it waits for her pass.",
    'bytes_changed': "The file on disk is not the one Athena cleared; it waits for her pass again.",
    'bad_signature': ("Athena's stamp does not verify. If the installation's key (SECRET_KEY) was "
                      "changed, every stamp is void until Athena's pass re-stamps the files."),
    'issuer_wchq': 'issuer wchq is not accepted yet',
    'unknown_issuer': "The stamp names an issuer this installation does not know.",
    'unreadable': "The file cannot be read, so its stamp cannot be checked.",
}


def _key() -> bytes:
    from django.conf import settings
    return f'athena-document:{settings.SECRET_KEY}'.encode()


def _instance() -> str:
    from apps.core.services.report_hooks import _instance_uuid
    return _instance_uuid() or ''


def stored_sha256(doc) -> Optional[str]:
    """sha256 of the document's stored bytes (its file, else its inline content); None if unreadable."""
    from apps.docs.views.upload_view import _decode_inline_content, document_file
    path = document_file(doc)
    hasher = hashlib.sha256()
    if path and os.path.exists(path):
        with open(path, 'rb') as f:
            for chunk in iter(lambda: f.read(65536), b''):
                hasher.update(chunk)
        return hasher.hexdigest()
    inline = _decode_inline_content(doc)
    if inline is not None:
        hasher.update(inline)
        return hasher.hexdigest()
    return None


def _message(stamp: dict) -> bytes:
    return (f"document:{_instance()}:{stamp['document_id']}:{stamp['sha256']}:"
            f"{stamp['cleared_by']}:{stamp['when']}").encode()


def sign(doc, cleared_by) -> dict:
    """Athena's stamp for this document's stored bytes, now."""
    digest = stored_sha256(doc)
    if digest is None:
        raise ValueError('the file cannot be read, so it cannot be stamped')
    stamp = {'issuer': ISSUER_ATHENA, 'alg': ALG_HMAC, 'document_id': doc.pk, 'sha256': digest,
             'cleared_by': cleared_by, 'when': int(time.time() * 1000)}
    stamp['sig'] = hmac.new(_key(), _message(stamp), hashlib.sha256).hexdigest()
    return stamp


def verify(doc) -> Tuple[bool, str]:
    """(True, '') when the stamp is Athena's and the bytes are what she cleared; else (False, code)."""
    stamp = (((doc.config or {}).get('quarantine') or {}).get('stamp')
             if isinstance(doc.config, dict) else None)
    if not isinstance(stamp, dict) or not stamp.get('sig'):
        return False, 'no_stamp'
    issuer, alg = stamp.get('issuer'), stamp.get('alg')
    if issuer == ISSUER_WCHQ:
        return False, 'issuer_wchq'                 # HQ's public-key stamp: not built, never passed
    if issuer != ISSUER_ATHENA or alg != ALG_HMAC:
        return False, 'unknown_issuer'
    if stamp.get('document_id') != doc.pk:
        return False, 'bad_signature'
    expected = hmac.new(_key(), _message(stamp), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, str(stamp['sig'])):
        return False, 'bad_signature'
    digest = stored_sha256(doc)
    if digest is None:
        return False, 'unreadable'
    if not hmac.compare_digest(digest, str(stamp.get('sha256') or '')):
        return False, 'bytes_changed'
    return True, ''


def has_stamp(doc) -> bool:
    """A stamp is present (cheap: for lists). Serving verifies it in full."""
    q = (doc.config or {}).get('quarantine') if isinstance(doc.config, dict) else None
    return bool(isinstance(q, dict) and isinstance(q.get('stamp'), dict) and q['stamp'].get('sig'))


def hold_again(doc, code: str) -> None:
    """A stamp that failed at serve: the document goes back to Athena's queue, with the reason."""
    config = dict(doc.config or {})
    q = dict(config.get('quarantine') or {})
    q.update(status='sanitized', athena_cleared=False, reason=REASONS.get(code, code), stamp_failed=code)
    # Kept through her re-clearance: the attack rules count failures, not the current state.
    q['stamp_failures'] = (q.get('stamp_failures') or [])[-19:] + [{'code': code, 'at': int(time.time() * 1000)}]
    q.pop('stamp', None)
    config['quarantine'] = q
    type(doc).objects.filter(pk=doc.pk).update(config=config)
    doc.config = config


# ── what a document holds: a file, a link to someone else's file, or none (the lead, 2026-11-29) ──

FILE, LINK, NO_FILE = 'file', 'link', 'no_file'


def file_kind(doc) -> str:
    """'file': bytes WebClerk stores (inline, or under uploads/document or the quarantine folder);
    'link': a path to a file outside WebClerk's storage, shown as a pointer and never served;
    'no_file': a text record (a readme pointer, or nothing) with no bytes to serve."""
    import os
    from django.conf import settings
    from apps.docs.views.upload_view import _decode_inline_content, document_file, servable_file
    config = doc.config if isinstance(doc.config, dict) else {}
    if config.get('inline_content_b64'):
        return FILE
    path = doc.path if isinstance(doc.path, dict) else {}
    if path.get('key'):
        if servable_file(doc) or path.get('storage') == 'quarantine':
            return FILE
        full = document_file(doc)
        quarantine = os.path.realpath(os.path.join(str(settings.DATA_DIR), 'quarantine')) + os.sep
        if full and full.startswith(quarantine):
            return FILE
        return LINK
    if any(path.get(k) for k in ('local', 'full', 'file')):
        return LINK
    return NO_FILE
