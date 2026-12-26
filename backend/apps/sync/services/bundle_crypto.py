"""
Bundle encryption — Fernet symmetric encryption for sync payloads.

Uses the Connection's shared key to derive a Fernet key.
Cheap, fast, and standard (AES-128-CBC with HMAC-SHA256).

A payload travels inside the request, whole, or not at all. An envelope never names a file: a
path means something only on the machine that wrote it, and a server that opens a path a peer
names tells that peer what is on its disk (S1-013).
"""

import base64
import hashlib
import json

from cryptography.fernet import Fernet
from django.conf import settings

#: Room left in a request for what travels beside the encrypted payload (key, sequence, echo).
ENVELOPE_ROOM = 4 * 1024


class PayloadTooLarge(ValueError):
    """The payload does not fit in one request to the partner."""


class NotAnEnvelope(ValueError):
    """What was received is not an encrypted payload of this kind."""


def _derive_fernet_key(shared_key: str) -> bytes:
    """Derive a Fernet key from the connection's shared key."""
    digest = hashlib.sha256(shared_key.encode()).digest()
    return base64.urlsafe_b64encode(digest)


def largest_envelope() -> int:
    """The most bytes of encrypted payload one request carries: what the receiving WebClerk
    reads of a request (DATA_UPLOAD_MAX_MEMORY_SIZE), less the room for the rest of the body."""
    return settings.DATA_UPLOAD_MAX_MEMORY_SIZE - ENVELOPE_ROOM


def encrypt_payload(payload: dict, shared_key: str) -> dict:
    """Encrypt a payload dict: {"encrypted": "<token>", "inline": true}.

    Raises PayloadTooLarge, before anything is sent, when the partner would refuse the request
    for its size."""
    raw = json.dumps(payload, separators=(",", ":")).encode()
    token = Fernet(_derive_fernet_key(shared_key)).encrypt(raw)
    if len(token) > largest_envelope():
        raise PayloadTooLarge(
            f"This bundle is {len(token) // 1024} KB encrypted and one request carries at most "
            f"{largest_envelope() // 1024} KB. Send it in smaller parts: fewer records or lines in each bundle.")
    return {"encrypted": token.decode(), "inline": True}


def decrypt_payload(envelope: dict, shared_key: str) -> dict:
    """Decrypt a payload envelope back to the original dict. Only what the envelope itself
    carries is read: an envelope that carries no encrypted text is not one (NotAnEnvelope)."""
    token = envelope.get("encrypted") if isinstance(envelope, dict) else None
    if not isinstance(token, str) or not token:
        raise NotAnEnvelope('an encrypted payload is {"encrypted": "<text>"}')
    raw = Fernet(_derive_fernet_key(shared_key)).decrypt(token.encode())
    return json.loads(raw)
