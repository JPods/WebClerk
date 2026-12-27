"""A carrier's keys: each company enters its own, on the carrier's Connection.

connection~keys        which keys this carrier needs and which are set; never a value
connection~keep_keys   {"keys": {"client_id": "..."}} keeps them in encryption.credentials, which no
                       read shows. A key not sent, or sent blank, stays as it was; null removes it.
Both are an owner's or an admin's (access.CONNECTION_KEY_ROLES), whatever a role may edit.
"""
from __future__ import annotations

from apps.core.services.door import Refused


def _carrier_class(connection):
    from .base import carrier_class
    if not (connection.config or {}).get('carrier_code'):
        raise Refused(409, 'not_a_carrier', f'{connection.name} is not a carrier Connection, so it takes no carrier keys.')
    return carrier_class(connection)


def _held(connection) -> dict:
    from apps.sync.services.connections import ConnectionNotOwned, credentials
    try:
        return credentials(connection)
    except ConnectionNotOwned as e:
        raise Refused(409, 'connection_not_owned', str(e))


def _answer(connection, cls) -> dict:
    held = _held(connection)
    portal = str((connection.config or {}).get('developer_portal') or '')
    return {'keys': [{'name': k.name, 'label': k.label, 'needed': k.needed, 'set': bool(held.get(k.name))}
                     for k in cls.keys],
            'developer_portal': portal if portal.startswith('https://') else '',
            'status': connection.status}


def show_keys(ctx) -> dict:
    return _answer(ctx.obj, _carrier_class(ctx.obj))


def keep_keys(ctx) -> dict:
    from apps.sync.services.connections import set_credentials
    cls = _carrier_class(ctx.obj)
    sent = ctx.data.get('keys')
    if not isinstance(sent, dict) or not all(v is None or isinstance(v, str) for v in sent.values()):
        raise Refused(400, 'keys_required', 'Send keys as names and text.')
    known = [k.name for k in cls.keys]
    if set(sent) - set(known):
        # The names are not repeated back: a key pasted into the wrong box could be one.
        raise Refused(400, 'unknown_key', f'{cls.carrier_name} takes: {", ".join(known) or "no keys"}.')
    held = _held(ctx.obj)
    changed = []
    for name, value in sent.items():
        if value is not None and not value.strip():
            continue
        held[name] = (value or '').strip()
        changed.append(name)
    if changed:
        set_credentials(ctx.obj, held)
        ctx.obj.save(update_fields=['encryption'])
    return {**_answer(ctx.obj, cls),
            'process_note': f'connection~keep_keys: {", ".join(changed) or "nothing"} changed'}


def register() -> None:
    from apps.core.services.access import CONNECTION_KEY_ROLES
    from apps.core.services.verbs import register_command
    # keys: rows of name, label and whether each is set; never a value.
    answer = {'says': ('developer_portal',), 'tells': ('keys',), 'roles': CONNECTION_KEY_ROLES}
    register_command('connection', 'keys', show_keys, **answer)
    register_command('connection', 'keep_keys', keep_keys, **answer)
