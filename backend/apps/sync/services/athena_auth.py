"""Athena token — the shared secret between an instance and WC HQ.

Kept on the Connection with its other keys, encrypted (connection_keys.py; never config: config is
shown in the UI and returned by the API). This server sends it to its partner and compares what the
partner sends with it.
"""
from __future__ import annotations

from django.http import JsonResponse


def athena_token(connection) -> str:
    from apps.sync.services import connection_keys
    return connection_keys.read(connection, 'athena_token')


def set_athena_token(connection, token: str) -> None:
    from apps.sync.services import connection_keys
    connection_keys.write(connection, {'athena_token': token})


def keep_token(ctx) -> dict:
    """Keep the token WC_HQ gave this installation, on its WC_HQ Connection.

    connection~athena_token, {"token": "..."}. The /setup page calls it after registering; until
    2026-12-25 it saved the token in a Setting, which every login can read (D3-04)."""
    from apps.core.services.door import Refused
    from apps.sync.services.connection_keys import KeysUnavailable
    from apps.sync.services.connections import WCHQ_RELATIONSHIP_IDA, refusal
    if ctx.obj.ida != WCHQ_RELATIONSHIP_IDA:
        raise Refused(409, 'not_the_wchq_connection',
                      f'The WC_HQ token is kept on the Connection {WCHQ_RELATIONSHIP_IDA}, not on {ctx.obj.name}.')
    token = ctx.data.get('token')
    if not isinstance(token, str) or len(token.strip()) < 32:
        raise Refused(400, 'token_required', 'Send the token WC_HQ answered with.')
    try:
        set_athena_token(ctx.obj, token.strip())
    except KeysUnavailable as e:
        raise refusal(e)
    ctx.obj.save(update_fields=['encryption'])
    return {'id': ctx.obj.pk, 'kept': True}


def register() -> None:
    from apps.core.services.access import CONNECTION_KEY_ROLES
    from apps.core.services.verbs import register_command
    # Its one caller is the /setup page, where an administrator registers the installation.
    register_command('connection', 'athena_token', keep_token, roles=CONNECTION_KEY_ROLES, says=('kept',))


def validate_athena(request):
    """(connection, None) for a request carrying `Authorization: Athena <token>` that
    matches an active Connection of this database; (None, JsonResponse) otherwise."""
    from apps.sync.models.connection import Connection

    header = request.META.get('HTTP_AUTHORIZATION', '')
    if not header.startswith('Athena '):
        return None, JsonResponse({'error': 'Missing Authorization: Athena <token>'}, status=401)
    token = header[7:].strip()
    if not token:
        return None, JsonResponse({'error': 'Empty Athena token'}, status=401)

    from apps.sync.services.connection_keys import KeysUnavailable, matching
    from apps.sync.services.connections import ConnectionNotOwned, require_own
    try:
        connection = matching(Connection.objects.filter(status='active', is_active=True), 'athena_token', token)
        if connection is not None:
            return require_own(connection), None
    except KeysUnavailable:              # the reason is in the log: it is this server's to correct
        return None, JsonResponse({'error': 'This WebClerk cannot check tokens at the moment'}, status=503)
    except ConnectionNotOwned:           # a restored copy holds the original's token: not its to answer by
        pass
    return None, JsonResponse({'error': 'Athena token not recognized'}, status=403)
