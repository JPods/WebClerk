"""At start, name the Connections that are on and belong to another database, or to none."""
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
