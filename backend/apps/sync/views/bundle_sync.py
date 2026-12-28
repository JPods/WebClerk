"""
Bundle sync endpoints — receive incoming bundles, validate keys.

POST /wcapi/sync/receive/
  Header: X-Sync-Key: <shared key>
  Body: {"idempotency_key": "uuid", "sequence": N, "encrypted_payload": {...}, ...}
  Returns: {"ack": true, "echo": "...", "dt_received": <ms>}

Features:
  - Idempotency: the same idempotency_key, or with no key the same content, is stored once
  - Encryption: decrypts payload using connection's shared key
  - Sequence: records sequence for ordered processing
"""

import hashlib
import json
import logging
import time

from django.db import transaction
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status

from apps.core.services.door import Refused
from apps.sync.models.connection import Connection
from apps.sync.models.bundle import Bundle
from apps.sync.services import bundle_record
from apps.sync.services.bundle_crypto import decrypt_payload

logger = logging.getLogger(__name__)

#: What a sender is told when its encrypted payload cannot be read, whatever the reason.
NOT_DECRYPTED = ("The encrypted payload could not be read. Send {\"encrypted\": \"<text>\"} made with this "
                 "Connection's key, whole, inside the request.")


def _content_key(payload, is_test: bool) -> str:
    """The key of a bundle sent without one: the hash of its decrypted content (the envelope is
    encrypted afresh each time), so the same content sent again is the same bundle."""
    canon = json.dumps({"payload": payload, "test": is_test}, sort_keys=True, separators=(",", ":"), default=str)
    return "sha256:" + hashlib.sha256(canon.encode()).hexdigest()


class BundleReceiveView(APIView):
    """Accept an incoming bundle from a connected system.

    Authentication is via X-Sync-Key header matched against the Connection's sync key
    (services/connection_keys.py).  No Django user auth — machine-to-machine.
    Receiving stores the bundle; it writes nothing else, whatever its type (Bill, 2026-12-18, Q354:
    data from a synced connection waits for approval). A person imports it with their own role:
    POST /wcapi/bundle/<id>/import/, the Import button of the Connection Console.
    """

    authentication_classes = []
    permission_classes = []

    def post(self, request):
        key = request.headers.get("X-Sync-Key", "")
        if not key:
            return Response(
                {"ack": False, "error": "missing X-Sync-Key header"},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        matched = Connection.by_sync_key(key)

        if not matched:
            return Response(
                {"ack": False, "error": "invalid key"},
                status=status.HTTP_403_FORBIDDEN,
            )

        data = request.data or {}
        dt_received = int(time.time() * 1000)
        is_test = bool(data.get("test", False))

        # Decrypt payload
        encrypted_envelope = data.get("encrypted_payload")
        if encrypted_envelope and isinstance(encrypted_envelope, dict):
            try:
                payload = decrypt_payload(encrypted_envelope, key)
            except Exception:
                # One sentence whatever went wrong: the reason is ours to read, in the log.
                logger.warning("sync receive: connection %s sent a payload that could not be decrypted",
                               matched.pk, exc_info=True)
                return Response({"ack": False, "error": NOT_DECRYPTED}, status=status.HTTP_400_BAD_REQUEST)
            # The guard at the gate read ciphertext; what it decrypts to is read here, the same way.
            from common.middleware.secret_guard import refusal
            blocked = refusal(request, payload)
            if blocked is not None:
                return blocked
        else:
            payload = data.get("payload", data)

        ack = {"ack": True, "echo": data.get("echo", ""), "dt_received": dt_received, "test": is_test}
        idempotency_key = str(data.get("idempotency_key") or "") or _content_key(payload, is_test)

        # One at a time per Connection, so two copies arriving together store one bundle.
        with transaction.atomic():
            Connection.objects.select_for_update().get(pk=matched.pk)
            existing = Bundle.objects.filter(
                connection=matched, direction="pull", config__idempotency_key=idempotency_key,
            ).first()
            if existing:
                return Response({**ack, "bundle_id": str(existing.id), "duplicate": True})

            named = payload if isinstance(payload, dict) else {}
            if named.get("bundle_uuid") and Bundle.objects.filter(
                    connection=matched, direction="pull", config__bundle_uuid=named["bundle_uuid"]).exists():
                # The uuid names the bundle to both sides (status, approval, callback): other
                # content under a uuid already used is a new bundle and needs its own.
                return Response(
                    {"ack": False, "error": f"A bundle with bundle_uuid {str(named['bundle_uuid'])[:64]} was already "
                                            "received over this Connection, with other content. Send a corrected "
                                            "bundle under a new bundle_uuid."},
                    status=status.HTTP_409_CONFLICT)
            bundle_config = {"idempotency_key": idempotency_key, "sequence": data.get("sequence", 0)}
            if named.get("bundle_uuid"):
                bundle_config["bundle_uuid"] = named["bundle_uuid"]
            if named.get("type"):
                bundle_config["type"] = str(named["type"])[:100]
            try:
                bundle = bundle_record.make(
                    payload,
                    connection=matched,
                    direction="pull",
                    model_name=str(named.get("model_name") or named.get("type") or "")[:100],
                    config=bundle_config,
                    status="",                      # received; a person imports it (bundle~import)
                    response={"dt_received": dt_received, "test": is_test},
                )
            except Refused as refused:              # a sequence that is no number, a bundle_uuid that is no text
                return Response({"ack": False, "error": refused.message}, status=refused.status)

        return Response({**ack, "bundle_id": str(bundle.id)})
