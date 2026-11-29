"""WC_HQ publishes its security advisory; any instance can read what HQ says.

    manage.py security_advisory --show
        What WC_HQ's advisory says about this instance (asks HQ, checks the signature).

  On WC_HQ only:
    manage.py security_advisory --make-key
        A new signing key. Prints the public key (goes into every instance's .env as
        WCHQ_ADVISORY_PUBLIC_KEY) and the private key once (goes into WC_HQ's .env as
        WCHQ_ADVISORY_PRIVATE_KEY, nowhere else).
    manage.py security_advisory --publish --release "2026-11-29" \\
            [--also-current <lock sha256> ...] [--fixed "ID|severity|summary|fixed_in" ...]
        Runs the security check on this tree first and refuses when it fails: HQ does not call a
        release current while it carries a known advisory. Then signs an advisory naming this
        tree's lock as current and writes it to WCHQ_ADVISORY_FILE, which
        /wcapi/get/bundle_security_advisory.json serves.

See apps/core/services/security_advisory.py for the format and the rule (an instance asks HQ;
HQ never reaches into an instance).
"""
import json
import os
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.core.services import security_advisory, security_check


class Command(BaseCommand):
    help = "Publish (WC_HQ) or read (any instance) the signed security advisory"

    def add_arguments(self, parser):
        parser.add_argument('--show', action='store_true')
        parser.add_argument('--make-key', action='store_true')
        parser.add_argument('--publish', action='store_true')
        parser.add_argument('--release', default='')
        parser.add_argument('--also-current', action='append', default=[],
                            help='Another lock sha256 that is still current (an earlier release with no advisory).')
        parser.add_argument('--fixed', action='append', default=[],
                            help='"ID|severity|summary|fixed_in": an advisory that releases before this one carry.')
        parser.add_argument('--no-scan', action='store_true', help='Publish without running the scanners (offline HQ).')

    def handle(self, *args, **o):
        if o['make_key']:
            private, public = security_advisory.make_key()
            self.stdout.write(f"WCHQ_ADVISORY_PUBLIC_KEY={public}     # every instance's .env")
            self.stdout.write(f"WCHQ_ADVISORY_PRIVATE_KEY={private}    # WC_HQ's .env only; shown once")
            return
        if o['publish']:
            return self._publish(o)
        for f in security_advisory.check() or [{'severity': 'pass', 'message': 'This instance is on a current release.', 'fix': ''}]:
            self.stdout.write(f"[{f['severity']}] {f['message']}" + (f"  -> {f['fix']}" if f['fix'] else ''))

    def _publish(self, o):
        private = os.environ.get('WCHQ_ADVISORY_PRIVATE_KEY') or ''
        if not private:
            from decouple import config
            private = config('WCHQ_ADVISORY_PRIVATE_KEY', default='')
        target = getattr(settings, 'WCHQ_ADVISORY_FILE', '') or ''
        if not private or not target:
            raise CommandError('Publishing needs WCHQ_ADVISORY_PRIVATE_KEY and WCHQ_ADVISORY_FILE in .env; only WC_HQ has them.')
        if not o['release']:
            raise CommandError('--release names the release instances are told to update to.')
        result = security_check.run(sections=('packages', 'platform', 'doors'), scan=not o['no_scan'])
        if result['verdict'] != 'pass':
            lines = '\n'.join(f"  [{f['severity']}] {f['message']}" for f in result['findings'])
            raise CommandError(f'Not published: this tree fails its own security check, so it is not a current release.\n{lines}')
        items = []
        for text in o['fixed']:
            parts = [p.strip() for p in text.split('|')]
            if len(parts) != 4 or parts[1] not in security_check.SEVERITIES:
                raise CommandError(f'--fixed "{text}": use "ID|severity|summary|fixed_in", severity one of {", ".join(security_check.SEVERITIES)}.')
            items.append(dict(zip(('id', 'severity', 'summary', 'fixed_in'), parts)))
        locks = [result['lock_sha256']] + [h for h in o['also_current'] if h != result['lock_sha256']]
        advisory = security_advisory.build(o['release'], locks, items)
        envelope = security_advisory.sign(advisory, private)
        public = getattr(settings, 'WCHQ_ADVISORY_PUBLIC_KEY', '') or ''
        if public:
            security_advisory.verify(envelope, public)     # the key pair matches, or this raises
        path = Path(target)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + '.tmp')
        tmp.write_text(json.dumps(envelope))
        tmp.replace(path)
        self.stdout.write(self.style.SUCCESS(
            f"Published {o['release']}: {len(locks)} current lock(s), {len(items)} advisory(ies) -> {path}"))
