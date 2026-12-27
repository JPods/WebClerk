"""Connections — where every key and outside endpoint lives (Bill, 2026-09-18).

Settings are read by every login, so no credential goes in one. A service this
server talks to — a carrier, a gateway, an API, SMTP, the Allie agent bus — is a
Connection record: config.channel names it, config.endpoint says where, and
encryption.credentials holds the keys, encrypted (connection_keys.py). `encryption` never leaves the
server (field_leaves.NEVER_EXPOSED); `config` is shown in the UI and returned by the API.

.env keeps only what is needed before the database can be trusted
(common/instance_env.py): the database password, SECRET_KEY, CONNECTION_KEYS_KEY, the WC_HQ support
link, the Alice and Andi logins, and OLLAMA_BASE_URL.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


class ConnectionUnavailable(Exception):
    """No single active Connection for a channel on this server."""


class ConnectionNotOwned(ConnectionUnavailable):
    """A Connection that belongs to another database: this one is a copy, or was moved."""


def require_own(connection):
    """The Connection, when this database owns it; raises ConnectionNotOwned otherwise.

    A restored copy holds the original's Connections, addresses and logins included. Nothing is
    sent over one, and no credential is read from one, until a person says it is this database's:
    by making it active at the screen (sync/behaviours.py) or with manage.py claim_connections."""
    from common import this_database
    try:
        here = this_database.identity()
    except this_database.NoIdentity as e:
        raise ConnectionNotOwned(f"Connection {connection.pk} ({connection.name}) is not used: {e}")
    if connection.owned_by == here:
        return connection
    owner = f'belongs to database {connection.owned_by}' if connection.owned_by else 'names no owner'
    raise ConnectionNotOwned(
        f"Connection {connection.pk} ({connection.name}) is not used: it {owner}, and this database is "
        f"{here}. If this database should use it, set its status to paused and save, then to active and save, "
        f"or run manage.py claim_connections --database {this_database.name()} --id {connection.pk}")


def active_connection(channel: str):
    """The one active Connection whose config.channel is `channel`. Raises ConnectionUnavailable
    when there is none or more than one — never guesses — and when another database owns it."""
    from apps.sync.models import Connection
    rows = list(Connection.objects.filter(status='active', is_active=True,
                                          config__channel=channel)[:2])
    if len(rows) != 1:
        raise ConnectionUnavailable(
            f"expected one active Connection with channel {channel!r} on this server, found {len(rows)}")
    return require_own(rows[0])


def credentials(connection) -> dict:
    """Every key by name, opened, '' for one not kept. Only this database's own: every service that logs in
    somewhere reads its login here, however it found the Connection, at the moment it needs it.
    Raises KeysUnavailable when this server cannot open them."""
    require_own(connection)
    from apps.sync.services import connection_keys
    return {name: connection_keys.read(connection, name) for name in connection_keys.NAMES}


def outbound_key(connection) -> str:
    """The shared bundle key, for sending to the partner; '' when none is set."""
    from apps.sync.services import connection_keys
    return connection_keys.read(require_own(connection), 'sync_key')


def set_credentials(connection, changes: dict) -> None:
    """Keep these keys, encrypted. None or '' removes one; one not named stays. The caller saves."""
    from apps.sync.services import connection_keys
    connection_keys.write(connection, changes)


def refusal(e: ConnectionUnavailable):
    """What a person who asked for this is told, as the door says it (door.Refused)."""
    from apps.core.services.door import Refused
    from apps.sync.services.connection_keys import KeysUnavailable
    if isinstance(e, KeysUnavailable):
        return Refused(503, 'connection_keys_unavailable', str(e))
    if isinstance(e, ConnectionNotOwned):
        return Refused(409, 'connection_not_owned', str(e))
    return Refused(409, 'connection_unavailable', str(e))


def wchq_link() -> tuple[str, str]:
    """(url, api_key) for WC_HQ — from .env, so support works when the database is damaged."""
    from django.conf import settings
    return (settings.WCHQ_URL or '').rstrip('/'), settings.WCHQ_API_KEY or ''


def connect_agent_bus():
    """psycopg2 connection to the Allie agent bus (channel 'agent_bus').

    config.endpoint is a libpq URI without the password, e.g.
    postgresql://williamjames@localhost/allie; a password, when one is needed,
    is encryption.credentials.password.
    """
    import psycopg2
    conn = active_connection('agent_bus')
    endpoint = (conn.config or {}).get('endpoint') or ''
    if not endpoint:
        raise ConnectionUnavailable(f"Connection {conn.pk} ({conn.name}) has no config.endpoint")
    password = credentials(conn).get('password') or None
    return psycopg2.connect(endpoint, password=password) if password else psycopg2.connect(endpoint)


# ── Speaking to WC_HQ ───────────────────────────────────────────────────
# An instance speaks to WC_HQ only (Bill, 2026-09-18)
#   1. to report an attack (reason='attack'), or
#   2. while an active Connection documents the relationship: ida 'wchq-conn-upstream',
#      status 'active'. New installs start active (free for the first two months); the
#      owner may deactivate it at any time, and then the instance is mute.
# Pulling public bundles is not speaking; registering, relaying, escalating and
# sending reviews are.
WCHQ_RELATIONSHIP_IDA = 'wchq-conn-upstream'


class WchqMute(Exception):
    """This instance does not speak to WC_HQ right now."""


def wchq_relationship():
    """The active Connection documenting this instance's relationship with WC_HQ, or None.
    Raises ConnectionNotOwned when the one here documents another database's."""
    from apps.sync.models import Connection
    conn = Connection.objects.filter(ida=WCHQ_RELATIONSHIP_IDA, status='active', is_active=True).first()
    return require_own(conn) if conn else None


def _wchq_relationship_is_anothers() -> bool:
    """True when this database is known to be a copy of another installation's. A database that
    cannot answer is not known to be one: an attack is still reported from a damaged database."""
    from django.db import DatabaseError
    from apps.sync.models import Connection
    try:
        conn = Connection.objects.filter(ida=WCHQ_RELATIONSHIP_IDA).exclude(owned_by='').first()
        if conn:
            require_own(conn)
    except ConnectionNotOwned:
        return True
    except DatabaseError:
        logger.exception('wchq: the Connection table could not be read')
    return False


def _relationship_or_mute():
    try:
        return wchq_relationship()
    except ConnectionNotOwned as e:
        raise WchqMute(f'mute: {e}')


def wchq_speak(reason: str = '') -> tuple[str, str]:
    """(url, api_key) when this instance may speak to WC_HQ; raises WchqMute otherwise."""
    url, key = wchq_link()
    if reason == 'attack':
        if _wchq_relationship_is_anothers():
            raise WchqMute(f"mute: '{WCHQ_RELATIONSHIP_IDA}' belongs to another database; this one is a copy")
    elif _relationship_or_mute() is None:
        raise WchqMute(f"mute: no active '{WCHQ_RELATIONSHIP_IDA}' Connection documents a relationship with WC_HQ")
    if not url or not key:
        raise WchqMute('mute: WCHQ_URL / WCHQ_API_KEY not set in .env')
    return url, key
