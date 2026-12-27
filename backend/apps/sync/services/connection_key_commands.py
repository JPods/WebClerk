"""A Connection's keys at the screen: which are set, entering them, and showing one to a superuser.

connection~keys        which keys this Connection takes and which are set; never a value
connection~keep_keys   {"keys": {"client_id": "..."}} keeps them, encrypted (connection_keys.py). A key not
                       sent, or sent blank, stays as it was; null removes it.
connection~reveal_key  {"key": "client_id"} answers with that one value.

The first two are an owner's or an admin's (access.CONNECTION_KEY_ROLES), whatever a role may edit. The third is
a superuser's own login and nobody else's: not an admin, an agent (whatever is ticked on it), an act-as, a
Connection, or our own code. Each value shown is in the Log, written in the same transaction, with who, which
Connection and which key, and never the value: when that row cannot be written nothing is shown.
"""
from __future__ import annotations

from typing import NamedTuple

from apps.core.services.door import Refused


class Takes(NamedTuple):
    name: str
    label: str
    needed: bool = True


#: What a person enters for each service this server talks to. A carrier says its own (carriers/base.py).
BY_CHANNEL = {
    'smtp': (Takes('username', 'Username'), Takes('password', 'Password')),
    'claude_api': (Takes('api_key', 'API key'),),
    'address_validation': (Takes('api_key', 'API key'),),
    'agent_bus': (Takes('password', 'Password', False),),
    'bundle': (), 'action_queue': (), 'import': (),
}
#: And for any other: a payment gateway takes the client ID, the client secret and the token.
ANY = (Takes('client_id', 'Client ID', False), Takes('client_secret', 'Client secret', False),
       Takes('token', 'Token', False), Takes('api_key', 'API key', False), Takes('username', 'Username', False),
       Takes('password', 'Password', False), Takes('account_number', 'Account number', False),
       Takes('signing_key', 'Signing key', False))
#: Kept here and entered elsewhere, or by the server itself.
LABELS = {'user_id': 'User ID', 'refresh_token': 'Refresh token', 'sync_key': 'Sync key (manage.py sync_setup connect)',
          'athena_token': 'WC_HQ token (the setup page)', **{k.name: k.label for k in ANY}}


def _takes(connection) -> tuple:
    config = connection.config or {}
    if config.get('carrier_code'):
        from apps.transactions.services.fulfillment.carriers.base import carrier_class
        return carrier_class(connection).keys
    return BY_CHANNEL.get(config.get('channel') or '', ANY)


def _own(connection):
    from apps.sync.services.connections import ConnectionNotOwned, refusal, require_own
    try:
        return require_own(connection)
    except ConnectionNotOwned as e:
        raise refusal(e)


def _answer(connection) -> dict:
    from apps.sync.services import connection_keys
    kept = set(connection_keys.names_set(connection))
    takes = _takes(connection)
    rows = [{'name': k.name, 'label': k.label, 'needed': k.needed, 'set': k.name in kept, 'enter': True} for k in takes]
    rows += [{'name': n, 'label': LABELS[n], 'needed': False, 'set': True, 'enter': False}
             for n in connection_keys.NAMES if n in kept - {k.name for k in takes}]
    portal = str((connection.config or {}).get('developer_portal') or '')
    return {'keys': rows, 'developer_portal': portal if portal.startswith('https://') else '',
            'status': connection.status}


def show_keys(ctx) -> dict:
    """Say which keys this Connection takes and which are set; never a value."""
    return _answer(_own(ctx.obj))


def keep_keys(ctx) -> dict:
    """Keep the keys a person entered, encrypted. One left blank stays as it was."""
    from apps.sync.services.connection_keys import KeysUnavailable
    from apps.sync.services.connections import refusal, set_credentials
    conn = _own(ctx.obj)
    known = [k.name for k in _takes(conn)]
    sent = ctx.data.get('keys')
    if not isinstance(sent, dict) or not all(v is None or isinstance(v, str) for v in sent.values()):
        raise Refused(400, 'keys_required', 'Send keys as names and text.')
    if set(sent) - set(known):
        # The names are not repeated back: a key pasted into the wrong box could be one.
        raise Refused(400, 'unknown_key', f'{conn.name} takes: {", ".join(known) or "no keys"}.')
    changes = {n: (v or '').strip() for n, v in sent.items() if v is None or v.strip()}
    if changes:
        try:
            set_credentials(conn, changes)
        except KeysUnavailable as e:
            raise refusal(e)
        conn.save(update_fields=['encryption'])
    return {**_answer(conn), 'process_note': f'connection~keep_keys: {", ".join(changes) or "nothing"} changed'}


def _is_a_superusers_own_login(actor) -> bool:
    user = actor.user
    return (actor.kind == 'user' and not actor.acting_as and user.is_active and user.is_superuser is True
            and getattr(user, 'role', '') != 'agent')


def reveal_key(ctx) -> dict:
    """Show a superuser one key, and write in the Log who saw it."""
    from apps.core.models.log import Log
    from apps.sync.services import connection_keys
    from apps.sync.services.connections import refusal
    if not _is_a_superusers_own_login(ctx.actor):
        raise Refused(403, 'superuser_only', 'Only a superuser, signed in as themselves, is shown a key.')
    conn, name = _own(ctx.obj), ctx.data.get('key')
    if name not in connection_keys.NAMES:
        raise Refused(400, 'unknown_key', f'Name one key: {", ".join(connection_keys.names_set(conn)) or "none is set here"}.')
    try:
        value = connection_keys.read(conn, name)
    except connection_keys.KeysUnavailable as e:
        raise refusal(e)
    if not value:
        raise Refused(404, 'key_not_set', f'{conn.name} has no {name}.')
    Log.write('audit', 'connection_key_revealed', user=ctx.actor.user, model_name='connection', record_id=conn.pk,
              name=f'{name} of {conn.name} was shown', details={'key': name, 'connection': conn.name})
    return {'key': name, 'value': value, 'process_note': f'connection~reveal_key: {name} shown'}


def register() -> None:
    from apps.core.services.access import CONNECTION_KEY_ROLES
    from apps.core.services.verbs import register_command
    # keys: rows of name, label and whether each is set; never a value.
    answer = {'says': ('developer_portal',), 'tells': ('keys',), 'roles': CONNECTION_KEY_ROLES}
    register_command('connection', 'keys', show_keys, **answer)
    register_command('connection', 'keep_keys', keep_keys, **answer)
    register_command('connection', 'reveal_key', reveal_key, roles=('superuser',), says=('key', 'value'))
