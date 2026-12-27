"""connection_keys — the key that encrypts what is kept on Connections (services/connection_keys.py).

    python manage.py connection_keys make               # a new installation: write CONNECTION_KEYS_KEY to .env
    python manage.py connection_keys check              # does every kept key open? writes nothing
    python manage.py connection_keys make --replace     # change it: the present one becomes CONNECTION_KEYS_PREVIOUS
    python manage.py connection_keys rotate --dry-run   # which Connections still use an earlier one
    python manage.py connection_keys rotate             # encrypt those again with the present one
    python manage.py connection_keys clear --id 70      # take every key off a Connection, to enter them again

    What looks like a key and stands as readable text elsewhere on a Connection stops the migration, and check
    names it. Say what it is:
    python manage.py connection_keys settle --id 70 --path config.api.token --as token      # encrypt it, under that name
    python manage.py connection_keys settle --id 70 --path config.api.token --remove
    python manage.py connection_keys settle --id 70 --path config.match_key --not-a-key     # leave it, and say no more

To change the key: make --replace, copy the new one to where the old one is kept, restart every WebClerk
process, rotate, then take CONNECTION_KEYS_PREVIOUS out of .env and restart. A backup of the database made
before the rotate still needs the earlier key.

Lost: the keys kept on Connections cannot be read by anyone. Clear each Connection and enter its keys
again. Nothing else in the database depends on it.

No key, and no value of one, is ever printed.
"""
import uuid

from cryptography.fernet import Fernet
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, transaction

BACK_IT_UP = ('Copy CONNECTION_KEYS_KEY from {path} to a safe place now, apart from the backups of the database. A backup '
              'of the database without it does not open the keys kept on Connections.')


class Command(BaseCommand):
    help = 'The key that encrypts the keys kept on Connections: make, check, rotate, clear'
    requires_system_checks = []          # the check this command answers would be printed before it

    def add_arguments(self, parser):
        parser.add_argument('action', choices=('make', 'check', 'rotate', 'clear', 'settle'))
        parser.add_argument('--replace', action='store_true', help='make: a new key; the present one is kept as an earlier one')
        parser.add_argument('--dry-run', action='store_true', help='rotate: say what would be done; change nothing')
        parser.add_argument('--id', type=int, action='append', default=[],
                            help='clear, settle: this Connection (for clear, may be repeated)')
        parser.add_argument('--path', default='', help='settle: where it stands, as check names it')
        parser.add_argument('--as', dest='as_name', default='', help='settle: encrypt it, under this name')
        parser.add_argument('--remove', action='store_true', help='settle: take it out')
        parser.add_argument('--not-a-key', action='store_true', help='settle: it is no key; leave it')

    def handle(self, *args, **opts):
        getattr(self, f'_{opts["action"]}')(opts)

    def _holding(self, rows=None):
        from apps.sync.models import Connection
        from apps.sync.services import connection_keys as ck
        rows = Connection.objects.all() if rows is None else rows
        return [c for c in rows.order_by('pk') if ck.names_set(c) or ck.not_encrypted(c.encryption)]

    def _make(self, opts):
        from apps.sync.services import connection_keys as ck
        from common.instance_env import env_path, set_env
        present = settings.CONNECTION_KEYS_KEY.strip()
        if present and not ck.is_a_key(present):
            self.stdout.write(self.style.WARNING('CONNECTION_KEYS_KEY is not a key of the right form.'))
            present = ''                 # nothing was ever encrypted with it
        if present and not opts['replace']:
            self.stdout.write('CONNECTION_KEYS_KEY: this installation has its own, kept.')
            return
        if present:
            try:
                ck.require_key()
            except ck.KeysUnavailable as e:
                raise CommandError(f'Nothing written. {e}')
            earlier = [present, *[k.strip() for k in settings.CONNECTION_KEYS_PREVIOUS.split(',') if k.strip()]]
            written = {'CONNECTION_KEYS_PREVIOUS': ','.join(earlier)}
        else:
            try:
                with transaction.atomic():
                    locked = [c for c in self._holding() if ck.is_encrypted(c)]
            except DatabaseError:
                locked = []                          # a new database has no Connection yet
            if locked:
                raise CommandError(
                    'Nothing written. This database already holds keys encrypted with a CONNECTION_KEYS_KEY, on Connections '
                    f'{", ".join(str(c.pk) for c in locked)}. Put that one back in {env_path()}. If it is lost, clear those '
                    'Connections first (connection_keys clear --id <id>), then make a new one.')
            written = {}
        set_env({**written, 'CONNECTION_KEYS_KEY': Fernet.generate_key().decode()})
        self.stdout.write(f'CONNECTION_KEYS_KEY: made and written to {env_path()} (not shown).')
        self.stdout.write(self.style.WARNING(BACK_IT_UP.format(path=env_path())))
        if present:
            self.stdout.write('Now restart every WebClerk process, then run manage.py connection_keys rotate.')

    def _check(self, opts):
        from apps.sync.services import connection_keys as ck
        try:
            ck.require_key()
        except ck.KeysUnavailable as e:
            raise CommandError(str(e))
        from apps.sync.models import Connection
        holding = self._holding()
        found = [p for c in Connection.objects.order_by('pk') for p in ck.problems(c)]
        if found:
            raise CommandError('\n'.join(found))
        self.stdout.write(f'Every key opens: {len(holding)} Connection(s) hold keys. Nothing else on any Connection looks '
                          f'like a key.')

    def _rotate(self, opts):
        from apps.sync.models import Connection
        from apps.sync.services import connection_keys as ck
        with transaction.atomic():
            wrong, renewed = [], []
            holding = self._holding(Connection.objects.select_for_update())
            for conn in holding:
                found = ck.problems(conn)
                if found:
                    wrong += found
                    continue
                names = ck.renew(conn)
                if names:
                    renewed.append(conn)
                    self.stdout.write(f'  Connection {conn.pk} {conn.name}: {", ".join(names)}')
            if wrong:
                raise CommandError('Nothing changed.\n' + '\n'.join(wrong))
            if not opts['dry_run']:
                for conn in renewed:
                    conn.save(update_fields=['encryption'])
        done = 'would be encrypted again' if opts['dry_run'] else 'encrypted again'
        self.stdout.write(f'{len(renewed)} Connection(s) {done} with the present key; {len(holding) - len(renewed)} already are.')
        if settings.CONNECTION_KEYS_PREVIOUS.strip() and not opts['dry_run']:
            self.stdout.write('Take CONNECTION_KEYS_PREVIOUS out of .env and restart. Keep the earlier key for as long as you keep '
                              'backups of the database made before now.')

    def _settle(self, opts):
        """Runs before the migration too, on a row it stopped at: so it changes only what it names, with update."""
        from apps.core.models.log import Log
        from apps.sync.models import Connection
        from apps.sync.services import connection_keys as ck
        ways = [bool(opts['as_name']), opts['remove'], opts['not_a_key']]
        if len(opts['id']) != 1 or not opts['path'] or sum(ways) != 1:
            raise CommandError('settle needs one --id, the --path that check named, and one of --as, --remove, --not-a-key.')
        if opts['as_name'] and opts['as_name'] not in ck.NAMES:
            raise CommandError(f'--as takes one of: {", ".join(ck.NAMES)}.')
        with transaction.atomic():
            conn = Connection.objects.select_for_update().filter(pk=opts['id'][0]).first()
            if conn is None:
                raise CommandError(f'No Connection {opts["id"][0]}.')
            if not isinstance(conn.encryption or {}, dict):
                raise CommandError(f'Connection {conn.pk}: encryption is not an object. Run connection_keys clear --id {conn.pk}.')
            conn.uuid = conn.uuid or uuid.uuid4()        # what is encrypted names its Connection by uuid
            path = next((p for p in ck.readable_keys(conn) if '.'.join(p) == opts['path']), None)
            if path is None:
                raise CommandError(f'Connection {conn.pk} has nothing that looks like a key at that path.')
            if opts['as_name']:
                if opts['as_name'] in ck.names_set(conn):
                    raise CommandError(f'Connection {conn.pk} has a {opts["as_name"]} already. If this one is not needed: --remove.')
                value = str(ck.value_at(conn, path))
                if ck.address_holds_one(value):
                    raise CommandError('That is an address with a key in it. Note the key, --remove the address, then enter both '
                                       'again: the address without it, and the key under Workflow > Keys.')
                try:
                    ck.write(conn, {opts['as_name']: value})
                except ck.KeysUnavailable as e:
                    raise CommandError(str(e))
                done = f'encrypted, as {opts["as_name"]}'
            if opts['not_a_key']:
                held = conn.encryption or {}
                conn.encryption = {**held, ck.NOT_KEYS: sorted({*(held.get(ck.NOT_KEYS) or []), opts['path']})}
                done = 'left: not a key'
            else:
                ck.take_out(conn, path)
                done = done if opts['as_name'] else 'removed'
            Connection.objects.filter(pk=conn.pk).update(**{path[0]: getattr(conn, path[0]), 'encryption': conn.encryption,
                                                              'uuid': conn.uuid})
            Log.write('audit', 'connection_key_settled', model_name='connection', record_id=conn.pk,
                      name=f'{conn.name}: {opts["path"]} {done}', details={'path': opts['path'], 'done': done})
        self.stdout.write(f'  Connection {conn.pk} {conn.name}: {opts["path"]} {done}.')

    def _clear(self, opts):
        from apps.core.models.log import Log
        from apps.sync.models import Connection
        from apps.sync.services import connection_keys as ck
        if not opts['id']:
            raise CommandError('Nothing cleared: name each Connection with --id.')
        with transaction.atomic():
            rows = list(Connection.objects.select_for_update().filter(pk__in=opts['id']).order_by('pk'))
            unknown = sorted(set(opts['id']) - {c.pk for c in rows})
            if unknown:
                raise CommandError(f'Nothing cleared: no Connection {", ".join(map(str, unknown))}.')
            for conn in rows:
                names = sorted({*ck.names_set(conn), *ck.not_encrypted(conn.encryption)})
                held = conn.encryption if isinstance(conn.encryption, dict) else {}
                conn.encryption = {n: v for n, v in held.items() if n in ck.NOT_SECRET}
                if isinstance(conn.config, dict) and conn.config.get('credentials'):
                    # Where keys were kept before encryption; sync.0017 stops on what it cannot place there.
                    conn.config = {n: v for n, v in conn.config.items() if n != 'credentials'}
                    names.append('config.credentials')
                conn.save(update_fields=['config', 'encryption'])
                Log.write('audit', 'connection_keys_removed', model_name='connection', record_id=conn.pk,
                          name=f'{conn.name}: its keys were removed at the server', details={'keys': names})
                self.stdout.write(f'  Connection {conn.pk} {conn.name}: removed {", ".join(names) or "nothing"}. Enter its keys again '
                                  f'(Workflow > Keys on the Connection).')
