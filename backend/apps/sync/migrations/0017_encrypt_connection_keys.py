"""The keys kept on Connections are encrypted (services/connection_keys.py).

Every readable value moves to its encrypted form in encryption.credentials: the ones already there, the WC_HQ
token beside them, and any left in config.credentials. The token WC_HQ keeps for an installation it registered
becomes a hash. A value already encrypted is opened, to know that this server's key is the right one, and left.

It stops, and changes nothing, when CONNECTION_KEYS_KEY is not set, or when a row holds something it cannot
place; it names every such row. There is no way back but a backup of the database: the code before this one
cannot read what this writes.
"""
import re
import uuid

from django.db import migrations

LOOKS_LIKE_A_KEY = re.compile(r'(^|_)(password|secret|key|tokens?)$', re.IGNORECASE)


class CannotPlace(Exception):
    pass


def _converted(conn):
    """(config, encryption) as they should stand, and the names of keys in config that are dropped because
    encryption, the one WebClerk uses, holds another value."""
    from apps.sync.services import connection_keys as ck
    config = dict(conn.config) if isinstance(conn.config, dict) else conn.config
    held = conn.encryption or {}
    if not isinstance(held, dict):
        raise CannotPlace('encryption is not an object')
    kept = held.get('credentials') or {}
    if not isinstance(kept, dict):
        raise CannotPlace('encryption.credentials is not an object')
    beside = {n: v for n, v in held.items() if n in ck.NOT_SECRET}
    strange = sorted(n for n, v in held.items() if v and n not in ck.NOT_SECRET + ('credentials', 'athena_token'))
    if strange:
        raise CannotPlace(f'encryption has names this WebClerk does not know: {", ".join(strange)}')
    dropped, values = [], {n: v for n, v in kept.items() if v}
    if held.get('athena_token'):
        values.setdefault('athena_token', held['athena_token'])
    if isinstance(config, dict):
        loose = config.pop('credentials', None) or {}
        if not isinstance(loose, dict):
            raise CannotPlace('config.credentials is not an object')
        for name, value in loose.items():
            if value and values.setdefault(name, value) != value:
                dropped.append(name)
        issued = config.pop('athena_token', None)
        if issued and conn.type == 'wchq-installation':
            beside.setdefault(ck.REGISTRATION, ck.token_hash(str(issued)))
        elif issued and values.setdefault('athena_token', issued) != issued:
            dropped.append('athena_token')
    unknown = sorted(set(values) - set(ck.NAMES))
    if unknown:
        raise CannotPlace(f'credentials have names this WebClerk does not know: {", ".join(unknown)}')
    sealed = {}
    for name, value in values.items():
        if ck.not_encrypted({'credentials': {name: value}}):
            if not isinstance(value, str):
                raise CannotPlace(f'{name} is not text')
            sealed[name] = ck.seal(conn, name, value)
        else:
            conn.encryption = {'credentials': {name: value}}
            ck.read(conn, name)                       # raises when it was saved with another key
            sealed[name] = value
    if not sealed and not beside:
        return config, (conn.encryption if not held else {}), dropped
    return config, {**beside, 'credentials': sealed}, dropped


def encrypt(apps, schema_editor):
    from apps.sync.services import connection_keys as ck
    Connection = apps.get_model('sync', 'Connection')
    ck.require_key()
    wrong, ready = [], []
    for conn in Connection.objects.order_by('pk'):
        before = (conn.uuid, conn.config, conn.encryption)
        conn.uuid = conn.uuid or uuid.uuid4()         # what is encrypted names its Connection by uuid
        try:
            config, encryption, dropped = _converted(conn)
        except (CannotPlace, ck.KeysUnavailable) as e:
            wrong.append(f'Connection {conn.pk} ({conn.name}): {e}')
            continue
        if before != (conn.uuid, config, encryption):
            ready.append((conn.pk, conn.uuid, config, encryption))
        if dropped:
            print(f'  sync.0017 Connection {conn.pk} ({conn.name}): config held another {", ".join(dropped)}, which WebClerk did '
                  f'not use. It is removed; the one in use is kept.')
        left = sorted(n for n, v in (config if isinstance(config, dict) else {}).items() if v and LOOKS_LIKE_A_KEY.search(n))
        if left:
            print(f'  sync.0017 Connection {conn.pk} ({conn.name}): config holds {", ".join(left)}, which every reader of '
                  f'the Connection sees. If it is a key, enter it under Workflow > Keys and take it out of config.')
    if wrong:
        raise RuntimeError('No key was encrypted and nothing was changed. These Connections hold something this step cannot '
                           'place:\n  ' + '\n  '.join(wrong) + '\nFor each: note its keys from where you got them, run '
                           'manage.py connection_keys clear --id <id>, run manage.py migrate again, and enter them.')
    for pk, own, config, encryption in ready:
        Connection.objects.filter(pk=pk).update(uuid=own, config=config, encryption=encryption)
    if ready:
        print(f'  sync.0017 keys encrypted, or old forms tidied, on {len(ready)} Connection(s)')


class Migration(migrations.Migration):

    dependencies = [('sync', '0016_carrier_leaves')]

    operations = [migrations.RunPython(encrypt)]
