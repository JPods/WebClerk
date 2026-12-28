"""The standing security check (Bill, 2026-11-29: "Athena and Alice should regularly check for
security updates").

The check is code, so the same instance gives the same answer every time. Athena owns the verdict:
`run()` gathers findings and returns one result with a digest. Alice owns the follow-up:
`tell_admin()` keeps ONE open Action to the system administrator while anything fails, and closes it
when a later check passes (the flagged_delete pattern).

What is checked
  packages   what is installed is what requirements.lock names; the scanners (pip-audit, npm audit)
             report no advisory, where they are installed and can reach their database
  platform   DEBUG, the frame header, the database role WebClerk connects as, agent logins
  doors      every route that answers without a login is on the known list
  advisory   the signed advisory pulled from WC_HQ (apps/core/services/security_advisory.py) says
             this release is current

A check that cannot run (no scanner, no network, no advisory key) is reported as 'not checked',
never as a pass.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import subprocess
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

PURPOSE = 'security-check'
#: Severities, worst first. 'high' and 'critical' fail the check; 'note' never does.
SEVERITIES = ('critical', 'high', 'medium', 'note')
FAILING = ('critical', 'high')
SCANNER_TIMEOUT = 180

#: Routes whose view lets a request in without a login at the permission layer, as looked at in
#: the security audit of 2026-11-29 (readmes/assessments/2026-11-29-wc3-security-audit, "the
#: doors"). Many of them gate inside: wcapi/<model>/ answers a guest only what the guest role may
#: see. A route that is not here fails the check until someone looks at its view and names it
#: (reaching an unlooked-at view is how a door opens). Taking a route off this list when its view
#: gains a permission is the tidy-up; a stale name here does no harm. Plain Django function views
#: have no permission classes and are not seen by this check.
KNOWN_PUBLIC = (
    'wcapi/<str:model_name>/',
    'wcapi/<str:model_name>/<int:record_id>/',
    'wcapi/<str:model_name>/<int:record_id>/<str:command>/',
    'wcapi/<str:model_name>/_receive/<str:provider>/',
    'wcapi/_<str:action>/',
    'wcapi/_image/<str:model_name>/<str:ida>/<str:size>',
    'wcapi/_inquiry/',
    'wcapi/_inquiry/start/',
    # A private link to one document: a random token in the body, an end date, a rate limit
    # (docs/services/share_links.py; Bill, 2026-12-17).
    'wcapi/_shared/',
    'wcapi/_system_info/',
    # An invited contact sets a password: a token from the emailed link, once (invitation.py).
    'wcapi/accept/',
    'wcapi/ai/alice/ask/',
    'wcapi/ai/coaching/',
    'wcapi/ai/episodes/feed/',
    'wcapi/login/',
    'wcapi/logout/',
    'wcapi/me/',
    # WCHQ only (WC_IS_HQ, else 404), rate-limited per address; subscribe asks for the token
    # registration returned and records no money (register_installation_view.py).
    'wcapi/register-installation/',
    'wcapi/register-installation/subscribe/',
    # A forgotten password: emails a link, answers the same to every address (invitation.py).
    'wcapi/reset/',
    # A stranger asks for an account: emails a link, signs nobody in (invitation.sign_up).
    'wcapi/signup/',
    'wcapi/sync/bundle/<str:bundle_uuid>/status/',
    'wcapi/sync/bundle/callback/',
    'wcapi/sync/form-library/',
    'wcapi/sync/receive/',
    'wcapi/token/',
    'wcapi/token_refresh/',
    'wcapi/webserving/search/',
)


def finding(code: str, severity: str, message: str, fix: str = '') -> dict:
    return {'code': code, 'severity': severity, 'message': message, 'fix': fix}


def _backend_dir() -> Path:
    from django.conf import settings
    return Path(settings.BASE_DIR)


# ── packages ─────────────────────────────────────────────────────────────

def lock_pins(text: str) -> dict:
    """{normalized name: version} from a requirements.lock."""
    pins = {}
    for line in text.splitlines():
        m = re.match(r'^([A-Za-z0-9_.\-]+)==([^\s\\]+)', line)
        if m:
            pins[re.sub(r'[-_.]+', '-', m.group(1)).lower()] = m.group(2)
    return pins


def lock_sha256() -> str:
    """The identity of this release's packages: the hash of the two lock files, backend then
    frontend. An advisory names the hashes that are current."""
    h = hashlib.sha256()
    for path in (_backend_dir() / 'requirements.lock', _backend_dir().parent / 'frontend' / 'package-lock.json'):
        h.update(path.read_bytes() if path.exists() else b'')
        h.update(b'\0')
    return h.hexdigest()


def installed_versions() -> dict:
    from importlib import metadata
    return {re.sub(r'[-_.]+', '-', (d.metadata['Name'] or '')).lower(): d.version
            for d in metadata.distributions() if d.metadata['Name']}


def check_lock(pins: Optional[dict] = None, installed: Optional[dict] = None) -> list:
    """Installed packages against the lock: a package at another version, or missing."""
    path = _backend_dir() / 'requirements.lock'
    if pins is None:
        if not path.exists():
            return [finding('lock_missing', 'high', 'requirements.lock is missing, so installs are not hash-checked.',
                            'Restore backend/requirements.lock from the release.')]
        pins = lock_pins(path.read_text())
    installed = installed_versions() if installed is None else installed
    off = sorted(f'{name} {installed.get(name, "missing")} (lock {want})'
                 for name, want in pins.items() if installed.get(name) != want)
    if not off:
        return []
    shown = ', '.join(off[:8]) + (f' and {len(off) - 8} more' if len(off) > 8 else '')
    return [finding('lock_drift', 'high', f'{len(off)} installed package(s) differ from requirements.lock: {shown}.',
                    'Run: pip install --require-hashes -r requirements.lock')]


def _run(cmd: list, cwd: Optional[Path] = None) -> Optional[str]:
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=SCANNER_TIMEOUT, cwd=str(cwd) if cwd else None)
        return done.stdout
    except (OSError, subprocess.SubprocessError) as exc:
        logger.info('security_check: %s did not run: %s', cmd[0], exc)
        return None


def scan_python() -> list:
    """pip-audit over the lock, where it is installed. Not installed or no answer: 'not checked'."""
    tool = [shutil.which('pip-audit')] if shutil.which('pip-audit') else (
        [shutil.which('uvx'), 'pip-audit'] if shutil.which('uvx') else None)
    lock = _backend_dir() / 'requirements.lock'
    if tool is None or not lock.exists():
        return [finding('python_scan_not_run', 'note', 'Python packages were not scanned: pip-audit is not installed here.',
                        'The WC_HQ advisory covers this release; install pip-audit to scan locally as well.')]
    out = _run(tool + ['-r', str(lock), '--disable-pip', '--no-deps', '-f', 'json'])
    try:
        deps = json.loads(out or '')['dependencies']
    except (ValueError, KeyError, TypeError):
        return [finding('python_scan_not_run', 'note', 'Python packages were not scanned: pip-audit gave no answer (no network?).', '')]
    bad = sorted({f"{d['name']} {d['version']}" for d in deps if d.get('vulns')})
    count = sum(len(d.get('vulns') or []) for d in deps)
    if not bad:
        return []
    return [finding('python_advisories', 'high', f'{count} known advisory(ies) in {len(bad)} Python package(s): {", ".join(bad[:8])}.',
                    'Update WebClerk to the current release; do not upgrade single packages on a live instance.')]


def scan_javascript() -> list:
    frontend = _backend_dir().parent / 'frontend'
    if not shutil.which('npm') or not (frontend / 'package-lock.json').exists():
        return [finding('javascript_scan_not_run', 'note', 'JavaScript packages were not scanned: npm or the lockfile is not here.', '')]
    out = _run([shutil.which('npm'), 'audit', '--json', '--package-lock-only'], cwd=frontend)
    try:
        counts = json.loads(out or '')['metadata']['vulnerabilities']
    except (ValueError, KeyError, TypeError):
        return [finding('javascript_scan_not_run', 'note', 'JavaScript packages were not scanned: npm audit gave no answer (no network?).', '')]
    high = counts.get('high', 0) + counts.get('critical', 0)
    rest = counts.get('moderate', 0) + counts.get('low', 0)
    if high:
        return [finding('javascript_advisories', 'high', f'{high} high or critical advisory(ies) in JavaScript packages ({rest} lower).',
                        'Update WebClerk to the current release.')]
    if rest:
        return [finding('javascript_advisories', 'medium', f'{rest} moderate or low advisory(ies) in JavaScript packages.',
                        'They are fixed in the next release.')]
    return []


# ── platform ─────────────────────────────────────────────────────────────

def check_platform() -> list:
    from django.conf import settings
    from django.db import connection
    out = []
    from apps.core.services.data_set import LIVE, data_set_kind
    if settings.DEBUG and data_set_kind() == LIVE:
        out.append(finding('debug_on', 'high', 'DEBUG is on for live data: errors show code and settings to whoever causes one.',
                           'Set DEBUG=False in .env and restart.'))
    if ('django.middleware.clickjacking.XFrameOptionsMiddleware' not in settings.MIDDLEWARE
            or getattr(settings, 'X_FRAME_OPTIONS', '') not in ('DENY', 'SAMEORIGIN')):
        out.append(finding('frame_header', 'high', 'X-Frame-Options is not sent, so another site can frame WebClerk.',
    if not (settings.DEBUG or settings.TESTING) and settings.CACHES['default']['BACKEND'].endswith('LocMemCache'):
        out.append(finding('limits_per_worker', 'high',
                           'CACHE_URL is not set, so each server process counts the rate limits by itself: with four, '
                           'a limit of 10 is 40, and a restart starts every count again.',
                           'Set CACHE_URL in .env to a Redis (CACHE_URL=redis://127.0.0.1:6379/2) and restart.'))
                           'Restore XFrameOptionsMiddleware and X_FRAME_OPTIONS in settings.'))
    if connection.vendor == 'postgresql':
        with connection.cursor() as cur:
            cur.execute('select current_user, rolsuper from pg_roles where rolname = current_user')
            row = cur.fetchone()
        if row and row[1]:
            out.append(finding('database_superuser', 'high',
                               f'WebClerk connects to PostgreSQL as {row[0]}, a superuser: a fault in WebClerk reaches every database.',
                               'Create a role that owns only the WebClerk databases and set LOCAL_DATABASE_USER to it.'))
    out += check_agent_logins()
    out += check_guest_logins()
    return out


def check_agent_logins() -> list:
    """An agent login that is a superuser passes every gate (security audit H3)."""
    from django.conf import settings
    from django.db.models import Q
    from apps.core.models import Contact
    emails = [e for e in (getattr(settings, k, '') for k in ('ALICE_WC_EMAIL', 'ANDI_WC_EMAIL', 'ATHENA_WC_EMAIL')) if e]
    rows = Contact.objects.filter(is_superuser=True).filter(Q(role='agent') | Q(email__in=emails))
    names = sorted(rows.values_list('email', flat=True))
    if not names:
        return []
    return [finding('agent_superuser', 'high', f'{len(names)} agent login(s) are superusers: {", ".join(names)}.',
                    'Clear is_superuser on them; an agent works through its role.')]


def check_guest_logins() -> list:
    """A contact with role 'guest' was made by the Cloudflare sign-in, removed 2026-12-25 (Q625:
    a guest is a visitor with no login row). None can sign in now; the rows are leftovers."""
    from apps.core.models import Contact
    n = Contact.objects.filter(role__iexact='guest').count()
    if not n:
        return []
    return [finding('guest_login', 'medium', f'{n} contact(s) have the role guest, left by the removed Cloudflare sign-in.',
                    'Run: manage.py remove_guest_logins (lists them), then with --apply.')]


# ── doors ────────────────────────────────────────────────────────────────

def public_routes() -> list:
    """Every route whose view lets a request in without a login: AllowAny, or no permission
    class at all on a DRF view."""
    from django.urls import URLPattern, URLResolver, get_resolver
    from rest_framework.permissions import AllowAny

    found = []

    def walk(patterns, prefix=''):
        for p in patterns:
            if isinstance(p, URLResolver):
                walk(p.url_patterns, prefix + str(p.pattern))
            elif isinstance(p, URLPattern):
                cls = getattr(p.callback, 'view_class', None) or getattr(p.callback, 'cls', None)
                perms = getattr(cls, 'permission_classes', None)
                if cls is not None and perms is not None and (not perms or AllowAny in perms):
                    found.append(prefix + str(p.pattern))
    walk(get_resolver().url_patterns)
    return sorted(set(found))


def check_doors(routes: Optional[list] = None, known: tuple = KNOWN_PUBLIC) -> list:
    routes = public_routes() if routes is None else routes
    new = [r for r in routes if r not in known]
    if not new:
        return []
    shown = ', '.join(new[:8]) + (f' and {len(new) - 8} more' if len(new) > 8 else '')
    return [finding('unlisted_public_route', 'high', f'{len(new)} route(s) answer without a login and are not on the known list: {shown}.',
                    'Look at each view; give it a permission, or name it in security_check.KNOWN_PUBLIC with the reason.')]


def check_door_list(rows: Optional[list] = None, door_list: Optional[tuple] = None) -> list:
    """No other doors (Bill, 2026-12-02). Four findings, each high: a route outside the named
    doors; a route a package opened; a plain view nobody looked at; a route nothing limits."""
    from apps.core.services import doors
    rows = doors.census() if rows is None else rows
    door_list = doors.doors() if door_list is None else door_list
    out = []

    def shown(items):
        items = sorted(set(items))
        return ', '.join(items[:8]) + (f' and {len(items) - 8} more' if len(items) > 8 else '')

    outside = [r['route'] for r in rows if not doors.route_door(r['route'], door_list)]
    if outside:
        out.append(finding('route_outside_doors', 'high',
                           f'{len(set(outside))} route(s) are registered outside the named doors: {shown(outside)}.',
                           'Remove the route, or name its prefix in apps/core/services/doors.DOORS with the reason.'))
    foreign = [f"{r['route']} ({r['view']})" for r in rows if not r['own'] and r['view'] not in doors.WIRED_VIEWS]
    if foreign:
        out.append(finding('package_opened_door', 'high',
                           f'{len(set(foreign))} route(s) are answered by a package, not by WebClerk: {shown(foreign)}.',
                           'Remove the package or its routes. If WebClerk wires the view on purpose, name it in doors.WIRED_VIEWS.'))
    unseen = [r['route'] for r in rows if r['own'] and r['function'] and r['route'] not in doors.FUNCTION_DOORS]
    if unseen:
        out.append(finding('unlisted_function_view', 'high',
                           f'{len(set(unseen))} plain view(s) are not on the looked-at list: {shown(unseen)}.',
    unlimited = [r['route'] for r in rows if r['own'] and not r['limited']]
    if unlimited:
        out.append(finding('route_without_a_limit', 'high',
                           f'{len(set(unlimited))} route(s) answer any number of requests: {shown(unlimited)}.',
                           'Give the DRF view its throttle, or wrap the plain view in common.rate_limit.rate_limited.'))
                           'Read the view: who may call it and what it returns. Then name it in doors.FUNCTION_DOORS.'))
    return out


def check_env_files(folder: Optional[Path] = None) -> list:
    """.env holds the database password, SECRET_KEY and the agent logins. It is for its owner
    only, and a copy of it is the same secret in a second place (Andi, 2026-12-02)."""
    import stat
    folder = _backend_dir() if folder is None else folder
    out, loose, spare = [], [], []
    for path in sorted(folder.glob('.env*')):
        if not path.is_file() or path.name in ('.env.template', '.env.example'):
            continue
        if stat.S_IMODE(path.stat().st_mode) & 0o077:
            loose.append(path.name)
        if re.search(r'\.(bak|old|orig|save|before|copy)|~$', path.name[4:], re.IGNORECASE):
            spare.append(path.name)
    if loose:
        out.append(finding('env_readable', 'high', f'{len(loose)} env file(s) can be read by other accounts on this machine: {", ".join(loose)}.',
                           'chmod 600 each file.'))
    if spare:
        out.append(finding('env_spare_copy', 'medium', f'{len(spare)} spare cop(ies) of the env file sit beside it: {", ".join(spare)}.',
                           'Delete them. Edit .env in place; a copy is the same secret in a second place.'))
    return out


# ── the result ───────────────────────────────────────────────────────────

SECTIONS = ('packages', 'platform', 'doors', 'advisory')


def run(sections: tuple = SECTIONS, scan: bool = True) -> dict:
    """Athena's check. {dt, lock_sha256, findings, verdict, digest}; verdict is 'fail' when any
    finding is high or critical, else 'pass'."""
    from django.utils import timezone
    findings = []
    if 'packages' in sections:
        findings += check_lock()
        if scan:
            findings += scan_python() + scan_javascript()
    if 'platform' in sections:
        findings += check_platform() + check_env_files()
    if 'doors' in sections:
        findings += check_doors() + check_door_list()
    if 'advisory' in sections:
        from apps.core.services import security_advisory
        findings += security_advisory.check()
    findings.sort(key=lambda f: (SEVERITIES.index(f['severity']), f['code']))
    result = {
        'checked_by': 'athena',
        'dt': timezone.now().strftime('%Y-%m-%dT%H:%M:%SZ'),
        'lock_sha256': lock_sha256(),
        'findings': findings,
        'verdict': 'fail' if any(f['severity'] in FAILING for f in findings) else 'pass',
    }
    result['digest'] = hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()
    return result


# ── Alice's follow-up ────────────────────────────────────────────────────

def _open_action():
    from apps.core.models import Action
    from apps.core.services.access import PORTAL_CLOSED_ACTION_STATUSES
    return (Action.objects.filter(purpose=PURPOSE).exclude(status__in=PORTAL_CLOSED_ACTION_STATUSES)
            .order_by('-id').first())


def _text(result: dict) -> tuple:
    failing = [f for f in result['findings'] if f['severity'] in FAILING]
    lines = []
    for f in result['findings']:
        lines.append(f"- [{f['severity']}] {f['message']}" + (f"\n  What to do: {f['fix']}" if f['fix'] else ''))
    return (f'Security check: {len(failing)} item(s) need attention',
            f"Athena's security check of {result['dt']} did not pass. Each item says what to do. This Action "
            f"closes itself when a later check passes.\n\n" + '\n'.join(lines))


def tell_admin(result: Optional[dict] = None) -> Optional[int]:
    """One open Action to the system administrator while the check fails; closed when it passes.
    Returns the Action's id, or None."""
    from apps.core.models import Action
    from apps.core.services import select_lists, system_admin
    result = result or run()
    action = _open_action()
    if result['verdict'] == 'pass':
        if action is not None:
            action.status = 'complete'
            action.save()
        return None
    admin = system_admin.current()
    if admin is None:
        logger.warning('security_check: the check failed and there is no system administrator to tell')
        return None
    if select_lists.unlisted('action', {'purpose': PURPOSE}):
        select_lists.add_value('action', 'purpose', PURPOSE, label='Security check')
    title, body = _text(result)
    if action is None:
        action = Action(purpose=PURPOSE, status='open', priority=1, assigned_to=[{'id': admin['id']}],
                        refs={'alice': {'source': PURPOSE}})
    action.action = {'en': title}
    action.description = {'en': body}
    action.refs = {**(action.refs or {}), 'alice': {
        'source': PURPOSE, 'checked_by': 'athena', 'dt': result['dt'], 'digest': result['digest'],
        'codes': [f['code'] for f in result['findings'] if f['severity'] in FAILING]}}
    action.save()
    return action.pk
