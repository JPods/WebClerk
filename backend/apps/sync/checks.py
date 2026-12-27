"""At start, name the Connections that are on and belong to another database, or to none, and those whose
keys this server cannot open."""
from django.core.checks import Warning as CheckWarning, register


@register('connections')
def connections_are_this_databases(app_configs, **kwargs):
    from django.db import DatabaseError
    from .models import Connection
    from .services.connections import ConnectionNotOwned, require_own
    refused = []
    try:
        for conn in Connection.objects.filter(status='active', is_active=True).order_by('pk'):
            try:
                require_own(conn)
            except ConnectionNotOwned as e:
                refused.append(CheckWarning(str(e), id='sync.W001'))
    except DatabaseError:
        return []              # no table yet: a database not migrated has no Connection to name
    return refused


@register('connections')
def connection_keys_open(app_configs, **kwargs):
    """A warning, not an error: the server runs, and each use of a key is refused with the same words
    (connection_keys.KeysUnavailable). An error would also stop the commands that put it right."""
    from django.db import DatabaseError
    from .models import Connection
    from .services import connection_keys
    try:
        holding = [c for c in Connection.objects.exclude(encryption=None).order_by('pk')
                   if connection_keys.names_set(c) or connection_keys.not_encrypted(c.encryption)]
    except DatabaseError:
        return []
    if not holding:
        return []
    try:
        connection_keys.require_key()
    except connection_keys.KeysUnavailable as e:
        return [CheckWarning(f'{e} Connections that hold keys: {", ".join(str(c.pk) for c in holding)}.', id='sync.W002')]
    return [CheckWarning(p, id='sync.W002') for c in holding for p in connection_keys.problems(c)]


def say_at_start() -> None:
    """wsgi.py and asgi.py: a server under gunicorn runs no system check, so its log is told here."""
    import logging
    from django.db import connection
    for warning in connection_keys_open(None):
        logging.getLogger(__name__).error('%s %s', warning.id, warning.msg)
    connection.close()                   # opened before the workers are made: none may inherit it
