"""
Export all model data to JSON files — one file per model.

Daily rolling backup managed by Alice. Disk space is cheap;
losing data is not. 7-day rolling window, one directory per day.

Only this server's own account can open what is written: folders 700, files 600. The JSON files
leave out password hashes and the credentials Connections hold (D3-05); the pg_dump beside them
is the whole database, for a restore.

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
from django.contrib.auth.base_user import AbstractBaseUser
from django.core.management.base import BaseCommand
from django.apps import apps
from django.core import serializers
from django.db import connection

EXPORT_KEEP_DAYS = 7


def withheld(model) -> set:
    """The columns of a model that are secrets, never written in a readable file: a login's password
    hash, and every field field_leaves.NEVER_EXPOSED names. A proxy shares its model's."""
    from apps.core.services.field_leaves import NEVER_EXPOSED, resolve_model
    concrete = model._meta.concrete_model
    out = {'password'} if issubclass(concrete, AbstractBaseUser) else set()
    for name in NEVER_EXPOSED:
        key, field = name.rsplit('.', 1)
        if resolve_model(key)._meta.concrete_model is concrete:
            out.add(field)
    return out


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
        data_dir = getattr(django_settings, 'DATA_DIR', None)
        base = str(data_dir) if data_dir else os.path.join(os.getcwd(), 'data')
        exports_root = os.path.join(base, 'exports')

        today = datetime.now(timezone.utc).strftime('%Y-%m-%d')
        target_dir = options.get('dir') or os.path.join(exports_root, today)
        if not options.get('dir'):
            os.makedirs(exports_root, exist_ok=True)
            os.chmod(exports_root, 0o700)     # one made before this rule is closed too
        os.makedirs(target_dir, exist_ok=True)

        models = apps.get_models()
        exported = 0
        errors = 0

        for model in models:
            model_name = model.__name__.lower()
            filepath = os.path.join(target_dir, f"{model_name}.json")

            try:
                secret = withheld(model)
                fields = ([f.name for f in (*model._meta.concrete_fields, *model._meta.many_to_many)
                           if f.name not in secret] if secret else None)
                data = serializers.serialize('json', model.objects.all(), indent=2, fields=fields)
                with open(filepath, 'w', encoding='utf-8') as f:
                    f.write(data)
                exported += 1
            except Exception as e:
                self.stderr.write(f"Error exporting {model._meta.label}: {e}")
                errors += 1

        self.stdout.write(self.style.SUCCESS(
            f"Exported {exported} models to {target_dir} ({errors} errors)"
        ))

        # pg_dump — fast restore path alongside portable JSON
        self._pg_dump(target_dir)

        if options.get('prune'):
            pruned = self._prune_old(exports_root)
            self.stdout.write(f"Pruned {pruned} old export(s)")

    def _pg_dump(self, target_dir: str):
        """Run pg_dump into the same daily directory."""
        db = connection.settings_dict
        db_name = db.get('NAME', '')
        if not db_name:
            self.stderr.write("pg_dump skipped — no database name in settings")
            return

        dump_path = os.path.join(target_dir, f"{db_name}.dump")
        cmd = ['pg_dump', '-Fc', db_name, '-f', dump_path]

        # Add connection params if not default
        host = db.get('HOST', '')
        port = db.get('PORT', '')
        user = db.get('USER', '')
        if host and host != 'localhost':
            cmd.extend(['-h', host])
        if port:
            cmd.extend(['-p', str(port)])
        if user:
            cmd.extend(['-U', user])

        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
            if result.returncode == 0:
                size = os.path.getsize(dump_path)
                self.stdout.write(f"pg_dump: {db_name}.dump ({size:,} bytes)")
            else:
                self.stderr.write(f"pg_dump failed: {result.stderr.strip()}")
        except FileNotFoundError:
            self.stderr.write("pg_dump not found — PostgreSQL client tools not installed")
        except subprocess.TimeoutExpired:
            self.stderr.write("pg_dump timed out after 5 minutes")
        except Exception as e:
            self.stderr.write(f"pg_dump error: {e}")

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