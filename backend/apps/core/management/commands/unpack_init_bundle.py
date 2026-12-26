"""Unpack a recommended set — Settings, Reports and the chart into a database.

uuid controls the merge: existing records are updated, missing ones created,
and the owner's own values are never overwritten. The merge itself lives in
apps/core/services/installation_init.py, which is also what the runtime uses when it
finds a definition set missing — one loader, one set of rules.

It loads whole or not at all: one record refused is an error, and nothing of the file is kept.
install.sh and db_init go on only when it succeeds.

Usage:
    python manage.py unpack_init_bundle                           # from init-bundle.json
    python manage.py unpack_init_bundle --input /tmp/init.json    # custom path
    python manage.py unpack_init_bundle --dry-run                 # show what would change
"""
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.core.services.package_manifest import PARTS, PackageRefused, read


class Command(BaseCommand):
    help = 'Import Settings + Reports from init-bundle.json (seed a new database)'

    def add_arguments(self, parser):
        parser.add_argument(
            '--input', type=str, default='init-bundle.json',
            help='Input file path (default: init-bundle.json in project root)',
        )
        parser.add_argument('--dry-run', action='store_true',
                            help='Show what would change without writing')

    def handle(self, *args, **options):
        from apps.core.services.installation_init import load_bundle, unwrap_envelope

        input_path = Path(options['input'])
        try:
            payload = read(input_path)
        except PackageRefused as e:
            raise CommandError(f'Nothing loaded. {e}') from e

        bundle = unwrap_envelope(payload)
        if bundle is None:
            raise CommandError(f"Nothing loaded. {input_path} carries none of {', '.join(PARTS)}.")

        dry_run = options['dry_run']
        counts = {k: len(bundle.get(k) or []) for k in PARTS}
        if not any(counts.values()):
            raise CommandError(f'Nothing loaded. {input_path} carries no records.')
        self.stdout.write(
            '\nInit bundle: ' + ', '.join(f"{n} {key.replace('_', ' ')}" for key, n in counts.items()))
        self.stdout.write(
            f"Source: {payload.get('source', bundle.get('source', '?'))} — "
            f"{payload.get('dt_exported', bundle.get('dt_exported', '?'))}")

        if dry_run:
            result = load_bundle(bundle, dry_run=True)
        else:
            from apps.core.services import bundle_import
            result = bundle_import.run('init', bundle, source=str(input_path), whole=True)

        label = 'Dry run' if dry_run else 'Result'
        for key in PARTS:
            part = result[key]
            self.stdout.write(
                f"{label} — {key}: {part['created']} created, {part['updated']} updated")

        if result['errors']:
            self.stdout.write(self.style.WARNING(f"\n{len(result['errors'])} error(s):"))
            for err in result['errors']:
                self.stdout.write(f'  {err}')
        if result.get('bundle_id'):
            self.stdout.write(f"Recorded as bundle #{result['bundle_id']}")
        if result['errors']:
            raise CommandError(f"{input_path}: {len(result['errors'])} error(s), listed above. {result['errors'][-1]}")
        self.stdout.write(self.style.SUCCESS('\nNo errors.'))
