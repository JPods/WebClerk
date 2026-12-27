"""The keys kept on a Connection: encrypted before they reach the database, opened only when used.

Connection.encryption.credentials.<name> holds {"fernet": "<ciphertext>"}. The cipher is Fernet, of the
``cryptography`` library (authenticated: what was changed or was saved with another key does not
open). What is encrypted names its Connection and its key, so a value moved to another row or another
name does not open there either.

The encryption key is the setting CONNECTION_KEYS_KEY, from .env and nowhere else: not in the database, so a
backup of the database alone opens nothing. CONNECTION_KEYS_PREVIOUS holds earlier ones while
``manage.py connection_keys rotate`` moves every row to the current one.

Every read and write of the column is here. ``connections.credentials`` and ``connections.set_credentials``
are the way in for a service: they ask first whether this database owns the Connection.

Two forms:
  - encrypted: everything in ConnectionCredentials. This server must send each of them, whole, to someone; the
    sync key and the WC_HQ token are also compared with what a partner sends, but the same value goes out.
  - hashed (SHA-256): the token WC_HQ issues to an installation, kept on that installation's Connection
    (``registration_token_sha256``). WC_HQ only ever compares it, and it is 256 random bits.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import uuid

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from apps.sync.models.connection_pydantic import ConnectionCredentials
from apps.sync.services.connections import ConnectionUnavailable
from common import known_secrets

logger = logging.getLogger(__name__)

NAMES = tuple(ConnectionCredentials.model_fields)
REGISTRATION = 'registration_token_sha256'
#: What stands in the column beside the credentials and is no key.
NOT_KEYS = 'not_keys'                # paths a person has said are no key (connection_keys settle --not-a-key)
NOT_SECRET = (REGISTRATION, NOT_KEYS, 'token_source', 'dt_registered', 'installation_id')

MISSING = ('CONNECTION_KEYS_KEY is not set, so the keys kept on Connections can be neither read nor saved. Put it back '
           'in backend/.env from your copy of it and restart. An installation that has never had one makes it with '
           'manage.py connection_keys make.')
MALFORMED = ('CONNECTION_KEYS_KEY (or a key in CONNECTION_KEYS_PREVIOUS) is not a key of the right form, so the keys kept '
             'on Connections can be neither read nor saved. Put back in backend/.env the one manage.py '
             'connection_keys make wrote, whole, and restart.')


class KeysUnavailable(ConnectionUnavailable):
    """The keys kept on Connections cannot be opened here; the message says what to set."""


# ── the cipher ──────────────────────────────────────────────────────────

def _fernets() -> list:
    """The current key first, then the earlier ones."""
    from django.conf import settings
    current = settings.CONNECTION_KEYS_KEY.strip()
    if not current:
        raise KeysUnavailable(MISSING)
    earlier = [k.strip() for k in settings.CONNECTION_KEYS_PREVIOUS.split(',') if k.strip()]
    try:
        return [Fernet(k) for k in (current, *earlier)]
    except ValueError:
        raise KeysUnavailable(MALFORMED) from None


def is_a_key(text: str) -> bool:
    try:
        return bool(Fernet(text.strip()))
    except ValueError:
        return False


def require_key() -> None:
    """Raises KeysUnavailable unless this server has an encryption key."""
    _fernets()


def _is_sealed(value) -> bool:
    return isinstance(value, dict) and set(value) == {'fernet'} and isinstance(value['fernet'], str)


def seal(connection, name: str, value: str) -> dict:
    if not connection.uuid:
        if connection.pk:
            raise ValueError(f'Connection {connection.pk} has no uuid. Run manage.py migrate.')
        connection.uuid = uuid.uuid4()        # not saved yet: the save keeps it
    known_secrets.register(value)
    whole = json.dumps({'connection': str(connection.uuid), 'name': name, 'value': value})
    return {'fernet': _fernets()[0].encrypt(whole.encode()).decode()}


def _open(connection, name: str, sealed, fernet) -> str:
    try:
        held = json.loads(fernet.decrypt(sealed['fernet'].encode()))
    except InvalidToken:
        held = {}
    if (held.get('connection'), held.get('name')) != (str(connection.uuid), name):
        raise KeysUnavailable(
            f"The {name} kept on Connection {connection.pk} ({connection.name}) does not open with this server's "
            f'CONNECTION_KEYS_KEY. Put back in backend/.env the key it was saved with, or add that one to '
            f'CONNECTION_KEYS_PREVIOUS, and restart. If that key is lost: manage.py connection_keys clear --id '
            f'{connection.pk}, then enter the keys again.')
    return known_secrets.register(held['value'])


# ── the column ──────────────────────────────────────────────────────────

def is_encrypted(connection) -> bool:
    """Whether anything kept here is encrypted already."""
    return any(_is_sealed(v) for v in _kept(connection).values())


def _column(connection) -> dict:
    return dict(connection.encryption) if isinstance(connection.encryption, dict) else {}


def _kept(connection) -> dict:
    kept = _column(connection).get('credentials')
    return dict(kept) if isinstance(kept, dict) else {}      # not_encrypted names one that is not


def names_set(connection) -> list:
    """The names of the keys kept here. Opens nothing."""
    kept = _kept(connection)
    return [n for n in NAMES if kept.get(n)]


def read(connection, name: str) -> str:
    """One key, opened; '' when none is kept."""
    sealed = _kept(connection).get(name)
    if not sealed:
        return ''
    if not _is_sealed(sealed):
        raise KeysUnavailable(f'The {name} on Connection {connection.pk} ({connection.name}) is not encrypted, so it is '
                              f'not used. Run manage.py migrate.')
    return _open(connection, name, sealed, MultiFernet(_fernets()))


def write(connection, changes: dict) -> None:
    """Keep these keys, encrypted; None or '' removes one, and one not named stays. The caller saves."""
    unknown = sorted(set(changes) - set(NAMES))
    if unknown:
        raise ValueError(f'not the name of a key kept on a Connection: {", ".join(unknown)}')
    given = ConnectionCredentials.model_validate({n: v or '' for n, v in changes.items()}).model_dump()
    kept = _kept(connection)
    for name in changes:
        kept.pop(name, None)
        if given[name]:
            kept[name] = seal(connection, name, given[name])
    connection.encryption = {**_column(connection), 'credentials': kept}


def remove_all(connection) -> list:
    """Take every key off, and say which there were. The caller saves."""
    kept = _kept(connection)
    if kept:
        connection.encryption = {**_column(connection), 'credentials': {}}
    return sorted(kept)


def not_encrypted(encryption) -> list:
    """The names of what the column would hold as readable text."""
    if not encryption:
        return []
    if not isinstance(encryption, dict):
        return ['encryption']
    kept = encryption.get('credentials') or {}
    if not isinstance(kept, dict):
        return ['credentials']
    return sorted([n for n, v in kept.items() if v and not _is_sealed(v)]
                  + [n for n, v in encryption.items() if v and n != 'credentials' and n not in NOT_SECRET])


def problems(connection) -> list:
    """Why keys kept here cannot be used, one sentence each. Never a value."""
    found = []
    clear = not_encrypted(connection.encryption)
    if clear:
        found.append(f'Connection {connection.pk} ({connection.name}) holds {", ".join(clear)} as readable text. '
                     f'Run manage.py migrate.')
    for name in names_set(connection):
        if name not in clear:
            try:
                read(connection, name)
            except KeysUnavailable as e:
                found.append(str(e))
    for path in readable_keys(connection):
        found.append(f'Connection {connection.pk} ({connection.name}) holds what looks like a key as readable text, in '
                     f'{".".join(path)}. {SETTLE.format(pk=connection.pk, path=".".join(path))}')
    return found


def renew(connection) -> list:
    """Encrypt again, with the current key, what an earlier one encrypted; the names of those. The caller saves."""
    current, kept, renewed = _fernets()[0], _kept(connection), []
    for name in names_set(connection):
        value = read(connection, name)
        try:
            _open(connection, name, kept[name], current)
        except KeysUnavailable:
            kept[name] = seal(connection, name, value)
            renewed.append(name)
    if renewed:
        connection.encryption = {**_column(connection), 'credentials': kept}
    return renewed


# ── keys left outside the column ────────────────────────────────────────

SETTLE = ('Say what it is: manage.py connection_keys settle --id {pk} --path {path} with --as <name>, which encrypts it '
          'under that name, --remove, or --not-a-key.')
#: A name that says its value is a key.
SAYS_KEY = re.compile(r'(^|_)(password|passwd|passphrase|pwd|secret|credentials?|token|bearer|authorization'
                      r'|(api|access|auth|private|signing|sync|secret|shared|encryption)_?key)$')
#: Of those, the names that are one of ours and can mean nothing else. ``token`` alone can.
PLAINLY = ('client_secret', 'password', 'api_key', 'signing_key', 'sync_key', 'athena_token', 'refresh_token')
#: Beneath these, every name of ours is a key: the Google sign-in kept its two under config.tokens.
HOLDERS = ('tokens', 'credentials')
#: An address with a password in it; the other form is ?api_key=... : a database's, with the login before the @
IN_AN_ADDRESS = re.compile(r'://[^/\s:@]*:[^/\s@]+@')


def _snake(name) -> str:
    return re.sub(r'(?<=[a-z0-9])(?=[A-Z])', '_', str(name)).lower().replace('-', '_').replace(' ', '_')


def address_holds_one(value: str) -> bool:
    return bool(IN_AN_ADDRESS.search(value)) or any(
        SAYS_KEY.search(_snake(n)) for n in re.findall(r'[?&]([^=&\s]+)=[^&\s]', value))


def _generated(value: str) -> bool:
    """Whether this reads as made by a machine: long, unbroken, letters and digits."""
    return (len(value) >= 16 and '://' not in value and not re.search(r'\s', value)
            and bool(re.search(r'[0-9]', value)) and bool(re.search(r'[A-Za-z]', value)))


def _leaves(held, path=()):
    if isinstance(held, dict):
        for name, value in held.items():
            yield from _leaves(value, (*path, str(name)))
    elif isinstance(held, list):
        for n, value in enumerate(held):
            yield from _leaves(value, (*path, str(n)))
    elif isinstance(held, str) and held.strip() or isinstance(held, (int, float)) and not isinstance(held, bool):
        yield path, held


def _looks_like_a_key(path, value) -> bool:
    if path == ('config', 'key') or isinstance(value, str) and address_holds_one(value):
        return True                      # config.key was once the sync key
    names = [_snake(n) for n in path[1:] if not n.isdigit()]
    name = names[-1] if names else ''
    if SAYS_KEY.search(name) or (set(names[:-1]) & set(HOLDERS) and name in NAMES):
        # A map names fields: {"token": "gateway_token"} says where a value goes, and is none.
        return path[0] in ('config', 'metadata') or not re.fullmatch(r'[a-z_][a-z_.]*', str(value))
    return isinstance(value, str) and bool(re.search(r'(^|_)(keys?|tokens|secrets)$', name)) and _generated(value)


def readable_keys(connection) -> list:
    """The paths, ('config', 'api', 'password'), of what looks like a key in any other JSON column, at any depth.
    config is what every reader of the Connection sees."""
    said = _column(connection).get(NOT_KEYS) or []
    columns = [f.name for f in connection._meta.concrete_fields
               if f.get_internal_type() == 'JSONField' and f.name != 'encryption']
    return [path for column in columns for path, value in _leaves(getattr(connection, column), (column,))
            if _looks_like_a_key(path, value) and '.'.join(path) not in said]


def plain_name(path) -> str:
    """The name to keep it under, when its own name leaves no doubt; else ''."""
    names = [_snake(n) for n in path[1:]]
    if path[0] not in ('config', 'metadata') or not names:
        return ''
    if names[-1] in PLAINLY or (set(names[:-1]) & set(HOLDERS) and names[-1] in NAMES):
        return names[-1]
    return ''


def _parent(connection, path):
    held = getattr(connection, path[0])
    for step in path[1:-1]:
        held = held[int(step)] if isinstance(held, list) else held[step]
    return held, int(path[-1]) if isinstance(held, list) else path[-1]


def value_at(connection, path):
    held, last = _parent(connection, path)
    return held[last]


def take_out(connection, path) -> None:
    """Empty that leaf; in an object, remove it. The caller saves."""
    held, last = _parent(connection, path)
    if isinstance(held, list):
        held[last] = ''                  # the ones after it keep their places
    else:
        del held[last]


# ── what a partner sends ────────────────────────────────────────────────

def matching(rows, name: str, sent: str):
    """The first of these Connections whose key of this name is the one sent (constant-time compare), or
    None. A row that does not open matches nothing; when none matched and one did not open, the
    answer is not known, and KeysUnavailable says so."""
    unread = None
    for conn in rows:
        try:
            kept = read(conn, name)
        except KeysUnavailable as e:
            logger.error('An incoming %s could not be compared: %s', name, e)
            unread = e
            continue
        if kept and hmac.compare_digest(kept.encode(), sent.encode()):
            return conn
    if unread is not None:
        raise unread
    return None


def token_hash(token: str) -> str:
    """How WC_HQ keeps a token it issued: 256 random bits, so a plain hash is enough."""
    return hashlib.sha256(token.encode()).hexdigest()
