"""The WC_HQ security advisory: HQ says which releases are current, an instance asks.

The rule (Bill, 2026-11-29): an instance asks HQ; HQ never reaches into an instance. A customer's
instance does not upgrade packages on its own, so the unit of a security fix is a WebClerk release.
HQ scans the release's packages, upgrades, runs the suite, and publishes an advisory naming the lock
hashes that are current and the advisories each older release carries.

The advisory is data. It is signed with HQ's Ed25519 key and checked here against the public key
in .env (WCHQ_ADVISORY_PUBLIC_KEY). It is never executed and never installs anything: the most a
forged or replayed advisory could do is open an Action asking an admin to look, and a bad
signature does not get that far.

The request carries nothing about the instance: no key, no instance id, no version.

Not active until WCHQ_ADVISORY_PUBLIC_KEY is set (it is set when WC_HQ serves advisories). Until
then check() reports 'not checked'.

The envelope:   {"advisory": "<json text>", "signature": "<base64 Ed25519 over that text>"}
The advisory:   {"format": 1, "issued": "2026-11-29T00:00:00Z", "release": "name",
                 "current_locks": ["<sha256>", ...],
                 "advisories": [{"id", "severity", "summary", "fixed_in"}]}
"""
from __future__ import annotations

import base64
import json
import logging
from datetime import datetime, timedelta, timezone as dt_timezone
from typing import Optional

logger = logging.getLogger(__name__)

PATH = '/wcapi/get/bundle_security_advisory.json'
FORMAT = 1
#: Format 2 adds refused_sha256: fingerprints of files known to be bad, which every Athena refuses
#: when its owner accepts blocklist updates (athena_network). Format 1 is still read.
FORMATS = (1, 2)
#: An advisory older than this is not trusted to be the latest (a replayed old one would hide a fix).
STALE_DAYS = 14
FETCH_TIMEOUT = 15


class BadAdvisory(Exception):
    """The envelope is not HQ's: bad signature, wrong format, or not readable."""


def sign(advisory: dict, private_key_b64: str) -> dict:
    """HQ's side: the envelope for an advisory."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    text = json.dumps(advisory, sort_keys=True)
    key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(private_key_b64))
    return {'advisory': text, 'signature': base64.b64encode(key.sign(text.encode())).decode()}


def make_key() -> tuple:
    """(private, public), base64. The private key stays on WC_HQ."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    key = Ed25519PrivateKey.generate()
    private = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(private).decode(), base64.b64encode(public).decode()


def verify(envelope: dict, public_key_b64: str) -> dict:
    """The advisory inside an envelope, once its signature is checked. Raises BadAdvisory."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:
        text = envelope['advisory']
        key = Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key_b64))
        key.verify(base64.b64decode(envelope['signature']), text.encode())
        advisory = json.loads(text)
    except InvalidSignature:
        raise BadAdvisory('the signature is not WC_HQ\'s')
    except (KeyError, TypeError, ValueError) as exc:
        raise BadAdvisory(f'the envelope is not readable: {exc}')
    if not isinstance(advisory, dict) or advisory.get('format') not in FORMATS:
        raise BadAdvisory(f'format {advisory.get("format") if isinstance(advisory, dict) else "?"} is not one of {FORMATS}')
    if advisory['format'] == 2 and not isinstance(advisory.get('refused_sha256'), list):
        raise BadAdvisory('format 2 carries refused_sha256, a list')
    if not isinstance(advisory.get('current_locks'), list) or not isinstance(advisory.get('advisories', []), list):
        raise BadAdvisory('current_locks or advisories is not a list')
    return advisory


def public_key() -> str:
    from django.conf import settings
    return getattr(settings, 'WCHQ_ADVISORY_PUBLIC_KEY', '') or ''


def fetch() -> Optional[dict]:
    """The envelope from WC_HQ, or None when HQ does not answer. Sends nothing about this instance."""
    import requests
    from apps.sync.services.connections import wchq_link
    base = wchq_link()[0]
    if not base:
        return None
    try:
        answer = requests.get(base + PATH, timeout=FETCH_TIMEOUT, allow_redirects=False)
        if answer.status_code != 200:
            return None
        body = answer.json()
        # wcapi wraps every answer as {status, data, ...}; the envelope is the data.
        return body['data'] if isinstance(body, dict) and isinstance(body.get('data'), dict) else body
    except (requests.RequestException, ValueError) as exc:
        logger.info('security_advisory: WC_HQ did not answer: %s', exc)
        return None


def judge(advisory: dict, lock_sha256: str, now: Optional[datetime] = None) -> list:
    """Findings for this instance from a verified advisory."""
    from apps.core.services.security_check import SEVERITIES, finding
    now = now or datetime.now(dt_timezone.utc)
    try:
        issued = datetime.strptime(advisory.get('issued', ''), '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=dt_timezone.utc)
    except ValueError:
        return [finding('advisory_unreadable', 'medium', 'The WC_HQ advisory has no readable issue date.', '')]
    if now - issued > timedelta(days=STALE_DAYS):
        return [finding('advisory_stale', 'medium',
                        f'The newest WC_HQ advisory this instance can get is from {advisory["issued"][:10]}, more than {STALE_DAYS} days old.',
                        'Check that this instance reaches WC_HQ.')]
    if lock_sha256 in advisory['current_locks']:
        return []
    items = [a for a in advisory.get('advisories', []) if isinstance(a, dict)]
    worst = min((SEVERITIES.index(a.get('severity')) for a in items if a.get('severity') in SEVERITIES), default=1)
    lines = '; '.join(f"{a.get('id', '?')} ({a.get('severity', '?')}): {a.get('summary', '')}" for a in items[:6])
    release = advisory.get('release') or 'the current release'
    return [finding('release_behind', SEVERITIES[min(worst, 2)],
                    f'This instance is not on a current WebClerk release ({release}).' + (f' Fixed since: {lines}.' if lines else ''),
                    f'Update WebClerk to {release}. Nothing installs itself; you choose when.')]


def check() -> list:
    """The advisory section of the security check."""
    from apps.core.services.security_check import finding, lock_sha256
    key = public_key()
    if not key:
        return [finding('advisory_not_active', 'note', 'WC_HQ advisories are not switched on for this instance (no WCHQ_ADVISORY_PUBLIC_KEY).', '')]
    envelope = fetch()
    if envelope is None:
        return [finding('advisory_not_reached', 'note', 'WC_HQ did not answer, so the release was not checked against its advisory.', '')]
    try:
        advisory = verify(envelope, key)
    except BadAdvisory as exc:
        return [finding('advisory_refused', 'medium', f'An advisory came from the WC_HQ address and was refused: {exc}.',
                        'Check WCHQ_URL and WCHQ_ADVISORY_PUBLIC_KEY in .env. Nothing was acted on.')]
    from apps.docs.services import athena_network
    athena_network.keep(advisory)
    return judge(advisory, lock_sha256())


# ── WC_HQ's side ─────────────────────────────────────────────────────────

def build(release: str, current_locks: list, advisories: list, now: Optional[datetime] = None,
          refused_sha256: Optional[list] = None) -> dict:
    """An advisory: format 1, or format 2 when it carries fingerprints of known-bad files."""
    now = now or datetime.now(dt_timezone.utc)
    advisory = {'format': FORMAT, 'issued': now.strftime('%Y-%m-%dT%H:%M:%SZ'), 'release': release,
                'current_locks': list(current_locks), 'advisories': list(advisories)}
    if refused_sha256 is not None:
        advisory.update(format=2, refused_sha256=sorted(set(refused_sha256)))
    return advisory


def served() -> Optional[dict]:
    """The envelope this instance serves as WC_HQ, or None when it serves none. The file is
    written by `manage.py security_advisory --publish`. It goes out through the bundle catalogue
    (bundle 'security_advisory', /wcapi/get/bundle_security_advisory.json): the public channel
    that already exists for what HQ publishes, so the advisory adds no route."""
    from pathlib import Path
    from django.conf import settings
    name = getattr(settings, 'WCHQ_ADVISORY_FILE', '') or ''
    if not name or not Path(name).is_file():
        return None
    try:
        envelope = json.loads(Path(name).read_text())
    except ValueError:
        return None
    return envelope if isinstance(envelope, dict) and {'advisory', 'signature'} <= set(envelope) else None
