"""Write the manifests of the package files (apps/core/services/package_manifest.py), after one was changed by
hand. The packers write their own.

    python manage.py stamp_packages                    # init-bundle.json and demo-bundle.json
    python manage.py stamp_packages /path/to/set.json
"""
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.core.services.package_manifest import PackageRefused, stamp

BACKEND = Path(__file__).resolve().parents[4]
SHIPPED = ('init-bundle.json', 'demo-bundle.json')


class Command(BaseCommand):
    help = 'Write the manifest beside each package file: version, commit, sha256, counts'

    def add_arguments(self, parser):
        parser.add_argument('files', nargs='*', help='Default: the two shipped packages')

    def handle(self, *args, **options):
        for path in options['files'] or [BACKEND / name for name in SHIPPED]:
            try:
                made = stamp(path)
            except (OSError, ValueError, PackageRefused) as e:
                raise CommandError(f'{path}: {e}') from e
            self.stdout.write(f"{Path(path).name}: {made['package']} version {made['version']}, packed {made['dt_packed']}")
