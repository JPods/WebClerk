"""The keys kept on Connections are encrypted (services/connection_keys.py).

Every readable value moves to its encrypted form in encryption.credentials: the ones already there, the WC_HQ
token beside them, any left in config.credentials, and any in config or metadata, at any depth, whose name leaves
no doubt (connection_keys.plain_name). The token WC_HQ keeps for an installation it registered becomes a hash. A value already encrypted is opened, to know that this server's key is the right one, and left.

It stops, and changes nothing, when CONNECTION_KEYS_KEY is not set, or when a row holds something it cannot
place, or something in any other JSON column that may be a key; it names every such row and what to run. There is no way back but a backup of the database: the code before this one
cannot read what this writes.
"""
import copy
import uuid

from django.db import migrations


class CannotPlace(Exception):
    pass


def _converted(conn):
    """(config, metadata, encryption) as they should stand, and the names of keys in config that are dropped
    because encryption, the one WebClerk uses, holds another value."""
    from apps.sync.services import connection_keys as ck
    config, metadata = conn.config, conn.metadata = copy.deepcopy(conn.config), copy.deepcopy(conn.metadata)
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
    doubtful = []
    for path in ck.readable_keys(conn):
        name, value = ck.plain_name(path), ck.value_at(conn, path)
        kept = values.get(name)
        if not name or not isinstance(value, str) or (kept and kept != value):
            doubtful.append('.'.join(path))
        else:
            values[name] = value
            ck.take_out(conn, path)
    if doubtful:
        raise CannotPlace('what looks like a key stands as readable text in ' + ', '.join(doubtful) + '. '
                          + ck.SETTLE.format(pk=conn.pk, path=doubtful[0]))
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
        return config, metadata, ({} if held else conn.encryption), dropped
    return config, metadata, {**beside, 'credentials': sealed}, dropped


def encrypt(apps, schema_editor):
    from apps.sync.services import connection_keys as ck
    Connection = apps.get_model('sync', 'Connection')
    ck.require_key()
    wrong, ready = [], []
    for conn in Connection.objects.order_by('pk'):
        before = (conn.uuid, conn.config, conn.metadata, conn.encryption)
        conn.uuid = conn.uuid or uuid.uuid4()         # what is encrypted names its Connection by uuid
        try:
            config, metadata, encryption, dropped = _converted(conn)
        except (CannotPlace, ck.KeysUnavailable) as e:
            wrong.append(f'Connection {conn.pk} ({conn.name}): {e}')
            continue
        if before != (conn.uuid, config, metadata, encryption):
            ready.append((conn.pk, {'uuid': conn.uuid, 'config': config, 'metadata': metadata, 'encryption': encryption}))
        if dropped:
            print(f'  sync.0017 Connection {conn.pk} ({conn.name}): config held another {", ".join(dropped)}, which WebClerk did '
                  f'not use. It is removed; the one in use is kept.')
    if wrong:
        raise RuntimeError('No key was encrypted and nothing was changed. These Connections hold something this step cannot '
                           'place:\n  ' + '\n  '.join(wrong) + '\nWhere a command is named, run it. For any other: note '
                           'its keys from where you got them and run manage.py connection_keys clear --id <id>. Then run '
                           'manage.py migrate again, and enter the keys that were cleared.')
    for pk, columns in ready:
        Connection.objects.filter(pk=pk).update(**columns)
    if ready:
        print(f'  sync.0017 keys encrypted, or old forms tidied, on {len(ready)} Connection(s)')


class Migration(migrations.Migration):

    dependencies = [('sync', '0016_carrier_leaves')]

    operations = [migrations.RunPython(encrypt)]
