"""
Export all model data to JSON files — one file per model.

Daily rolling backup managed by Alice. Disk space is cheap;
losing data is not. 7-day rolling window, one directory per day.

Old exports are removed only after tonight's was written and checked: every model's file is on disk
whole, and the dump can be read back (pg_restore --list). Otherwise the command fails, says what went
wrong, and removes nothing, so a run of bad nights never takes the last good copy.

Only this server's own account can open what is written: folders 700, files 600. The JSON files
leave out every table and column services/secret_columns.py lists: passwords, tokens, sessions and
the credentials Connections hold (D3-05). The pg_dump beside them is the whole database, for a restore.

Usage:
    python manage.py export_data              # today's export
    python manage.py export_data --prune      # export + prune old
    python manage.py export_data --dir /path  # custom output
"""
import os
import subprocess
import shutil
from datetime import datetime, timezone, timedelta

from django.conf import settings as django_settings
from django.core.management.base import BaseCommand, CommandError
from django.apps import apps
from django.core import serializers
from django.db import OperationalError, connection, connections, router, transaction

from apps.core.services.secret_columns import is_withheld_table, withheld_columns

EXPORT_KEEP_DAYS = 7


class Command(BaseCommand):
    help = "Export all model data to JSON files (daily rolling backup)"

    def add_arguments(self, parser):
        parser.add_argument('--dir', type=str, help='Custom output directory')
        parser.add_argument('--prune', action='store_true', help='Prune exports older than 7 days')

    def handle(self, *args, **options):
        before = os.umask(0o077)          # every folder, file and the dump: this account only
        try:
            self._export(options)
        finally:
            os.umask(before)

    def _export(self, options):
        if options.get('prune') and options.get('dir'):
            raise CommandError('--prune clears the daily exports folder, and --dir writes somewhere else. Use one of them.')
        data_dir = getattr(django_settings, 'DATA_DIR', None)
        base = str(data_dir) if data_dir else os.path.join(os.getcwd(), 'data')
        exports_root = os.path.join(base, 'exports')

        today = datetime.now(timezone.utc).strftime('%Y-%m-%d')
        target_dir = options.get('dir') or os.path.join(exports_root, today)
        if not options.get('dir'):
            os.makedirs(exports_root, exist_ok=True)
            os.chmod(exports_root, 0o700)     # one made before this rule is closed too
        os.makedirs(target_dir, exist_ok=True)

        models = [m for m in apps.get_models() if not is_withheld_table(m)]
        exported, failed, absent = 0, [], []
        tables = {}

        for model in models:
            model_name = model.__name__.lower()
            filepath = os.path.join(target_dir, f"{model_name}.json")

            try:
                alias = router.db_for_read(model)
                if alias not in tables:
                    tables[alias] = self._tables(alias)
                if model._meta.db_table not in tables[alias]:
                    absent.append(model._meta.label)      # not on this installation: it holds nothing to lose
                    continue
                secret = withheld_columns(model)
                fields = ([f.name for f in (*model._meta.concrete_fields, *model._meta.many_to_many)
                           if f.name not in secret] if secret else None)
                # Its own savepoint: a table that is not there fails alone, not every table after it.
                with transaction.atomic(using=alias):
                    data = serializers.serialize('json', model.objects.all(), indent=2, fields=fields)
                with open(filepath, 'w', encoding='utf-8') as f:
                    f.write(data)
                if os.path.getsize(filepath) != len(data.encode('utf-8')):
                    raise OSError(f'{filepath} was not written whole')
                exported += 1
            except Exception as e:
                failed.append(f'{model._meta.label}: {e}')

        # pg_dump — fast restore path alongside portable JSON
        dump_error = self._pg_dump(target_dir)
        if dump_error:
            failed.append(dump_error)
        if not exported:
            failed.append('no model was exported')

        self.stdout.write(f"Exported {exported} models to {target_dir} ({len(failed)} errors)")
        if absent:
            self.stdout.write(f"No table on this installation: {', '.join(absent)}")
        if failed:
            raise CommandError("The export is not complete, so no old export was removed. "
                               + '; '.join(str(f).strip() for f in failed))

        if options.get('prune'):
            pruned = self._prune_old(exports_root)
            self.stdout.write(f"Pruned {pruned} old export(s)")

    @staticmethod
    def _tables(alias: str) -> set:
        """The tables of one database. The side databases (webserving, conversion) are not made on every
        installation: one that does not exist holds none. The company's own must answer."""
        try:
            return set(connections[alias].introspection.table_names())
        except OperationalError as e:
            if alias != 'default' and 'does not exist' in str(e):
                return set()
            raise

    def _pg_dump(self, target_dir: str):
        """Dump the database into the same daily directory and read the dump back. What went wrong, or None."""
        db = connection.settings_dict
        db_name = db.get('NAME', '')
        if not db_name:
            return 'pg_dump: no database name in settings'

        dump_path = os.path.join(target_dir, f"{db_name}.dump")
        cmd = ['pg_dump', '-Fc', db_name, '-f', dump_path]
        # The connection Django itself uses, its password by the environment, never on the command line.
        for flag, key in (('-h', 'HOST'), ('-p', 'PORT'), ('-U', 'USER')):
            if db.get(key):
                cmd.extend([flag, str(db[key])])
        env = {**os.environ, **({'PGPASSWORD': str(db['PASSWORD'])} if db.get('PASSWORD') else {})}

        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=300, env=env)
            if result.returncode != 0:
                return f'pg_dump failed: {result.stderr.strip()}'
            size = os.path.getsize(dump_path)
            check = subprocess.run(['pg_restore', '--list', dump_path], capture_output=True, text=True, timeout=300)
            if check.returncode != 0 or not size or 'TABLE DATA' not in check.stdout:
                return f'pg_dump wrote a file that cannot be read back: {check.stderr.strip() or f"{size} bytes, no table data"}'
        except FileNotFoundError as e:
            return f'pg_dump: {e.filename} is not installed (PostgreSQL client tools)'
        except subprocess.TimeoutExpired:
            return 'pg_dump timed out after 5 minutes'
        except OSError as e:
            return f'pg_dump: {e}'
        self.stdout.write(f"pg_dump: {db_name}.dump ({size:,} bytes)")
        return None

    def _prune_old(self, exports_root: str) -> int:
        if not os.path.exists(exports_root):
            return 0
        cutoff = datetime.now(timezone.utc) - timedelta(days=EXPORT_KEEP_DAYS)
        pruned = 0
        for dirname in sorted(os.listdir(exports_root)):
            dirpath = os.path.join(exports_root, dirname)
            if not os.path.isdir(dirpath):
                continue
            try:
                dir_date = datetime.strptime(dirname, '%Y-%m-%d').replace(tzinfo=timezone.utc)
                if dir_date < cutoff:
                    shutil.rmtree(dirpath)
                    pruned += 1
            except ValueError:
                pass
        return pruned
