"""
pack_demo_bundle — Export Settings + demo data as a single baseline bundle.

Usage:
    python manage.py pack_demo_bundle --all                        # write demo-bundle.json
    python manage.py pack_demo_bundle --all --output /tmp/db.json  # custom path
    python manage.py pack_demo_bundle --all --dry-run              # show counts only
    python manage.py pack_demo_bundle --all --models operations   # projects, work orders, serials too

Creates a portable JSON file containing:
  1. All active Setting records (system foundation)
  2. Demo contacts, orgs, items, BOM, transactions, cash, GL entries

The bundle is designed for:
  - demo.webclerk.com (public read-only training)
  - Local download (user loads demo data, trains, then removes it)
  - New installation bootstrap (Settings + sample data)

It holds every row of the listed models, with its id. What a row names that is not in the bundle (a
member of staff, a deleted document) is left out of it, and counted.

All data records are tagged with the bundle's demo_source_tag on load,
enabling clean removal via remove_demo_data.
"""
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.core.models.setting import Setting
from apps.core.services.bundle_references import NOT_AN_ID, outside
from apps.core.services.demo_bundle import (BUNDLE_MODEL_LISTS, export_rows, privileged_contact_ids,
                                            sanitize_setting)
from apps.core.services.package_manifest import stamp


class Command(BaseCommand):
    help = 'Export Settings + demo data as a portable baseline bundle'

    def add_arguments(self, parser):
        parser.add_argument(
            '--output', type=str, default='demo-bundle.json',
            help='Output file path (default: demo-bundle.json)',
        )
        parser.add_argument('--dry-run', action='store_true',
                            help='Show counts without writing')
        parser.add_argument('--demo-source', type=str, default='demo-baseline',
                            help='The tag its records carry where it is loaded (default: demo-baseline)')
        parser.add_argument('--all', action='store_true',
                            help='Required: every row of the listed models goes in the file (sanitized, original '
                                 'ids). See apps/core/services/demo_bundle.py')
        parser.add_argument('--models', choices=sorted(BUNDLE_MODEL_LISTS), default='demo',
                            help='Which list of models to export (default: demo)')

    def handle(self, *args, **options):
        demo_source = options['demo_source']
        if not options['all']:
            raise CommandError('Every row of the listed models goes in the file, whoever it belongs to: '
                               'say so with --all.')
        if not demo_source.strip():
            raise CommandError('Name the dataset with --demo-source: it is how its records are found again.')
        if options['models'] != 'demo' and demo_source == 'demo-baseline':
            raise CommandError("demo-baseline is the sample company's tag, and removal takes every record that "
                               "carries it: name this dataset with --demo-source.")
        bundle = {
            'version': '1.0',
            'source': 'pack_demo_bundle',
            'dt_exported': datetime.now(timezone.utc).isoformat(),
            'demo_source_tag': demo_source,
            'settings': [],
            'data': {},
        }

        # ── Settings ───────────────────────────────────────────────────
        for s in Setting.objects.filter(is_active=True).order_by('purpose', 'parent_model'):
            if not s.uuid:
                continue
            bundle['settings'].append({
                'uuid': str(s.uuid),
                'ida': s.ida or '',
                'name': s.name or '',
                'scope': s.scope or 'system',
                'purpose': s.purpose or '',
                'parent_model': s.parent_model or '',
                'explanation': getattr(s, 'explanation', '') or '',
                'paths': getattr(s, 'paths', {}) or {},
                'config': s.config or {},
                'metadata': s.metadata or {},
                'prefs': s.prefs or {},
                'refs': s.refs or {},
            })

        self.stdout.write(f"Settings: {len(bundle['settings'])} records")

        # ── Demo data ──────────────────────────────────────────────────
        labels = BUNDLE_MODEL_LISTS[options['models']]
        excluded = privileged_contact_ids()
        bundle['settings'] = [sanitize_setting(s) for s in bundle['settings']]
        bundle['mode'] = 'preserve_ids'
        bundle['models'] = labels
        bundle['excluded_contact_count'] = len(excluded)
        for label in labels:
            try:
                bundle['data'][label] = export_rows(label, excluded)
            except ValueError as e:
                raise CommandError(f'Nothing packed. {e}') from e
            self.stdout.write(f"  {label}: {len(bundle['data'][label])} records")
        left_out, faults = Counter(), []
        for label, row, ref in outside(bundle['data']):
            if ref.fault == NOT_AN_ID and isinstance(ref.value, str) and ref.value.isascii() and ref.value.isdigit():
                ref.put(int(ref.value))      # an id kept as text; whether its record is here is asked below
            elif ref.fault:
                faults.append(f"{label} {row['id']}: {ref.path} {ref.value!r} {ref.fault}")
        if faults:
            raise CommandError('Nothing packed. ' + '; '.join(faults[:20]) + (f' (and {len(faults) - 20} more)' if len(faults) > 20 else ''))
        for label, _row, ref in outside(bundle['data']):
            ref.leave_out()
            left_out[f"{label} {ref.path} → {ref.label or 'no kind named'}"] += 1
        for what, count in sorted(left_out.items()):
            self.stdout.write(f'  left out, its record is not in the bundle: {what} ({count})')
        self.stdout.write(f"\nTotal: {len(bundle['settings'])} settings + "
                          f"{sum(map(len, bundle['data'].values()))} data records "
                          f"({len(excluded)} privileged contacts excluded)")
        self._write(bundle, options)

    def _write(self, bundle, options):
        if options['dry_run']:
            self.stdout.write(self.style.SUCCESS('\n(dry run — nothing written)'))
            return

        output_path = Path(options['output'])
        with open(output_path, 'w') as f:
            json.dump(bundle, f, indent=2, ensure_ascii=False, default=str)
        made = stamp(output_path)
        self.stdout.write(f"{made['package']} version {made['version']}")

        size_kb = output_path.stat().st_size / 1024
        self.stdout.write(self.style.SUCCESS(
            f"\nWritten to {output_path} ({size_kb:.0f} KB)"
        ))
