"""
Fire-and-forget Allie event capture.

Single source of truth — all WC3 boundary events route through here.
Never raises, never blocks the request cycle.

Only the database that owns the Allie bus tells Allie anything (connections.active_connection):
a restored copy's events are not live ones. A test run tells nobody.
"""
from __future__ import annotations

import json
import logging
import pathlib
import subprocess

logger = logging.getLogger(__name__)

_ALLIE_CAPTURE = pathlib.Path.home() / "Allie" / "scripts" / "allie-capture.py"
_ALICE_OBSERVE = pathlib.Path("/opt/andi/scripts/alice-observe.py")

_refusal_logged = None


def _refusal() -> Exception | None:
    """Why this database may not use the Allie bus; None when it may. Logged once per reason."""
    global _refusal_logged
    from apps.sync.services.connections import active_connection
    try:
        active_connection('agent_bus')
        return None
    except Exception as e:  # noqa: BLE001 — a capture never fails the request it reports
        if str(e) != _refusal_logged:
            logger.warning('Allie is not told: %s', e)
            _refusal_logged = str(e)
        return e


def may_tell_allie() -> bool:
    from django.conf import settings
    return not settings.TESTING and _refusal() is None


def _run(args: list[str]) -> None:
    try:
        subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        logger.warning('capture script did not start: %s', e)


def allie_capture(event: str, message: str = "", data: dict | None = None):
    """Send an event to Allie's capture script. Fire-and-forget."""
    if not _ALLIE_CAPTURE.exists() or not may_tell_allie():
        return
    args = [
        "python3", str(_ALLIE_CAPTURE),
        "--source", "WC3",
        "--event", event,
        "--message", message[:200],
    ]
    if data:
        args += ["--data", json.dumps(data)]
    _run(args)


def alice_observe(event: str, message: str):
    """A security event: to Alice's own script where a server has one, else to Allie.

    A server with that script need not have an Allie bus; it stays quiet only when the bus
    Connection it holds is another database's."""
    from django.conf import settings
    from apps.sync.services.connections import ConnectionNotOwned
    if settings.TESTING:
        return
    if not _ALICE_OBSERVE.exists():
        allie_capture(event, message)
    elif not isinstance(_refusal(), ConnectionNotOwned):
        _run(["python3", str(_ALICE_OBSERVE), "--event", event, "--message", message[:200]])
