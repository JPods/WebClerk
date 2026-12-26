"""
db_init: the first data of a WebClerk database.

  1. seed_freshstart      every seed command, in dependency order
  2. unpack_init_bundle   the Settings and Reports shipped with this release (init-bundle.json)
  3. register with WC_HQ  while Connection wchq-conn-upstream is active: it ships active, the owner may turn it off

Nothing is downloaded: an installation loads the copy shipped with its code, and newer definitions come
only when an admin pulls them (Bill, Q688). A step that fails stops the command.

    python manage.py db_init                    # all three
    python manage.py db_init --dry-run          # say what would be loaded
    python manage.py db_init --force            # pass --force to the seed commands
    python manage.py db_init --register-only    # step 3 alone

Prerequisite: migrations are applied (manage.py migrate).
"""
import hashlib
import json
import secrets
import urllib.request
from datetime import datetime, timezone

from django.core.management.base import BaseCommand, CommandError
from django.core.management import call_command


class Command(BaseCommand):
    help = 'The first data of a WebClerk database: seeds, then the Settings and Reports shipped with this release'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Say what would be loaded; change nothing')
        parser.add_argument('--force', action='store_true', help='Pass --force to the seed commands')
        parser.add_argument('--register-only', action='store_true', help='Only register with WC_HQ')

    def _register_with_wchq(self, base_url, timeout=30):
        """Register this installation with WCHQ and get an Athena token.

        Flow:
        1. Generate a local installation_id (UUID from the system Setting)
        2. POST to /wcapi/register-installation/ with the installation_id
        3. WCHQ returns a unique token for this installation
        4. Store the token in wchq-conn-downstream.encryption.athena_token
        5. Add the token to the Athena integrity manifest

        If WCHQ is unreachable, generates a local provisional token
        that can be upgraded later when WCHQ becomes available.

        Returns: (token, source) or (None, error_msg)
        """
        from apps.sync.models.connection import Connection

        # Get or create the downstream Connection
        conn = Connection.objects.filter(
            ida='wchq-conn-downstream', is_active=True,
        ).first()
        if not conn:
            return None, 'wchq-conn-downstream Connection not found'

        # Mute toward WC_HQ unless the owner documented the relationship (status active).
        from apps.sync.services.connections import ConnectionNotOwned, wchq_relationship
        try:
            relationship = wchq_relationship()
        except ConnectionNotOwned as e:
            return None, f'mute: {e}'
        if relationship is None:
            return None, ("mute: Connection wchq-conn-upstream is not active — set it active, "
                          "then run: manage.py db_init --register-only")

        # Already registered: the key is in .env (WCHQ_API_KEY) — never printed.
        from django.conf import settings as django_settings
        from common.instance_env import set_env
        if django_settings.WCHQ_API_KEY:
            self.stdout.write('  Already registered (WCHQ_API_KEY is set in .env)')
            return django_settings.WCHQ_API_KEY, 'existing'

        # The instance's identity: WC_INSTANCE_UUID (.env, written by init_instance_env)
        installation_id = django_settings.WC_INSTANCE_UUID
        if not installation_id:
            return None, 'WC_INSTANCE_UUID is not set — run: manage.py init_instance_env'
        from apps.core.models.setting import Setting

        # Get onboarding profile from company_profile Setting
        profile_setting = Setting.objects.filter(purpose='wc:company_profile').first()
        onboarding = {}
        company_info = {}
        if profile_setting and profile_setting.config:
            onboarding = profile_setting.config.get('onboarding', {})
            company = profile_setting.config.get('company', {})
            # Send non-sensitive company info (name, industry, locale — not tax_id)
            company_info = {
                'name': company.get('name', ''),
                'city': company.get('address', {}).get('city', ''),
                'state': company.get('address', {}).get('state', ''),
                'country': company.get('address', {}).get('country', ''),
            }

        # Try WCHQ registration
        register_url = f"{base_url.rstrip('/')}/wcapi/register-installation/"
        token = None
        source = None

        try:
            payload = json.dumps({
                'installation_id': installation_id,
                'dt_registered': datetime.now(timezone.utc).isoformat(),
                'company': company_info,
                'onboarding': onboarding,
            }).encode('utf-8')
            req = urllib.request.Request(
                register_url,
                data=payload,
                method='POST',
                headers={
                    'Content-Type': 'application/json',
                    'User-Agent': 'WebClerk3-db_init/1.0',
                },
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if resp.status in (200, 201):
                    data = json.loads(resp.read().decode('utf-8'))
                    token = data.get('token')
                    source = 'wchq'
        except Exception as e:
            self.stdout.write(self.style.WARNING(
                f'  WCHQ registration unavailable: {e}'
            ))

        # Fallback: generate provisional local token
        if not token:
            raw = f"{installation_id}:{secrets.token_hex(32)}:{datetime.now(timezone.utc).isoformat()}"
            token = hashlib.sha256(raw.encode()).hexdigest()
            source = 'provisional'
            self.stdout.write('  Generated provisional token (upgrade when WCHQ available)')

        # Store in .env — support must work when the database is damaged.
        set_env({'WCHQ_API_KEY': token})
        django_settings.WCHQ_API_KEY = token
        self.stdout.write(f'  WCHQ_API_KEY written to .env ({source})')

        # Add to Athena manifest for tamper detection
        try:
            call_command('athena_sign', stdout=self.stdout)
        except Exception:
            pass  # Athena is optional

        return token, source

    def handle(self, *args, **options):
        from apps.core.services.installation_init import load_from_disk

        if not options['register_only']:
            bundle, err = load_from_disk()
            if bundle is None:
                raise CommandError(f'Nothing loaded. {err}')
            held = f"{len(bundle.get('settings', []))} settings, {len(bundle.get('reports', []))} reports"
            if options['dry_run']:
                self.stdout.write(f'Would run seed_freshstart, then load the shipped set ({held}). Nothing changed.')
                return
            call_command('seed_freshstart', **({'force': True} if options['force'] else {}), stdout=self.stdout)
            call_command('unpack_init_bundle', stdout=self.stdout)
            self.stdout.write(self.style.SUCCESS(f'Loaded: the seeds and the shipped set ({held}).'))

        from apps.core.services.alice_connections import _hq_base_url
        token, source = self._register_with_wchq(_hq_base_url())
        self.stdout.write(self.style.SUCCESS(f'Registered with WC_HQ ({source}).') if token
                          else self.style.WARNING(f'Not registered with WC_HQ: {source}'))
