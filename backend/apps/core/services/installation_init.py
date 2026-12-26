"""Installation init — how an installation gets what it has not been given.

An installation that has no report definitions, no chart of accounts, or no
GL role map is not broken and must not be told that it is. While it runs it
loads what it is missing from this release's shipped copy and carries on;
www.webclerk.com is asked for its current set when a person asks (db_init, the
settings bootstrap), never by the server on its own. Only when no shipped copy
is on disk is there anything to report.

Three sources, in order of authority:

    1. WC_HQ            the *current* recommendation — /wcapi/get/bundle_<name>.json
    2. init-bundle.json the *shipped* recommendation — this release's copy on disk
    3. the installation what the owner has since decided — never overwritten

Loading is a baseline merge on uuid: missing records and missing keys are
added, existing values are left exactly as the owner set them. Asking HQ can
fill a default the owner never had. It can never change one they chose.

The link to HQ is a Connection record that Alice creates
(apps/core/services/alice_connections.py) — visible, editable, and switchable
off by the owner. Which bundle carries which definition set is declared once,
in apps/core/services/bundle_catalogue.py.

This module is the only place that fetches or loads a bundle. ``db_init``,
``unpack_init_bundle`` and the runtime self-heal all come through here.
"""
from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# This release's shipped copy — backend/init-bundle.json.
GIT_BUNDLE_PATH = Path(__file__).resolve().parents[3] / 'init-bundle.json'

FETCH_TIMEOUT = 30
#: The most a bundle from WC_HQ may weigh. The shipped init set is under 4 MB.
LARGEST_BUNDLE = 16 * 1024 * 1024


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """WC_HQ answers at the address asked, or the fetch fails: a redirect is not followed."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.URLError(f'it redirected to another address ({code}), which is not followed')


def _not_hq(url: str) -> str:
    """Why this address is not WC_HQ's, or ''. https, and the host this installation knows WC_HQ
    by (WCHQ_URL in .env, else webclerk.com): the Connection's endpoint is shown and edited in the
    Console, so it is not what says where WC_HQ is."""
    from urllib.parse import urlsplit
    from apps.core.services.alice_connections import _hq_base_url
    asked, known = urlsplit(url), urlsplit(_hq_base_url())
    if asked.scheme != 'https':
        return f'bundles are fetched over https only, not from {asked.scheme or "no scheme"}://{asked.hostname or ""}'
    if (asked.hostname or '').lower() != (known.hostname or '').lower():
        return (f'{asked.hostname} is not WC_HQ ({known.hostname}); the WC_HQ Connection\'s endpoint was changed. '
                f'Set it back, or load a file you trust at the shell (unpack_init_bundle --input).')
    return ''


# ---------------------------------------------------------------- fetching


def unwrap_envelope(payload: Any) -> dict | None:
    """A bundle, whether or not it arrived inside the API envelope.

    Every WC3 JSON endpoint answers ``{status, error, code, message, data}``,
    so a bundle served by HQ is nested under ``data``. A bundle read from disk
    is not. Accept both and return the bundle itself.
    """
    if not isinstance(payload, dict):
        return None
    if _carries_records(payload):
        return payload
    inner = payload.get('data')
    if isinstance(inner, dict) and _carries_records(inner):
        return inner
    return None


def _carries_records(payload: dict) -> bool:
    return any(k in payload for k in ('settings', 'reports', 'gl_accounts'))


def fetch_from_hq(name: str = 'init', *, url: str | None = None,
                  timeout: int = FETCH_TIMEOUT) -> tuple[dict | None, str]:
    """A named bundle from WC_HQ, through the Connection. Returns (bundle, error).

    ``url`` overrides the Connection — for an operator pointing db_init at a
    specific host, at the shell. An address taken from the Connection must be WC_HQ's own, over
    https (bundle door review B10). Either way no redirect is followed and the answer is at most
    LARGEST_BUNDLE.
    """
    from apps.core.services.alice_connections import bundle_url

    if url is None:
        url, err = bundle_url(name)
        if err:
            return None, err
        err = _not_hq(url)
        if err:
            return None, f'WC_HQ was not asked: {err}'

    try:
        req = urllib.request.Request(url, headers={
            'Accept': 'application/json',
            'User-Agent': 'WebClerk3-init-bundle/1.0',
        })
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=timeout) as resp:
            if resp.status != 200:
                return None, f'WC_HQ returned HTTP {resp.status} for {url}'
            raw = resp.read(LARGEST_BUNDLE + 1)
            if len(raw) > LARGEST_BUNDLE:
                return None, f'WC_HQ answered with more than {LARGEST_BUNDLE // (1024 * 1024)} MB for {url}; not loaded'
            payload = json.loads(raw.decode('utf-8'))
    except urllib.error.URLError as exc:
        return None, f'WC_HQ unreachable: {exc.reason}'
    except json.JSONDecodeError as exc:
        return None, f'WC_HQ returned invalid JSON: {exc}'
    except Exception as exc:
        return None, f'WC_HQ fetch failed: {exc}'

    bundle = unwrap_envelope(payload)
    if bundle is None:
        return None, f'WC_HQ response for "{name}" carried no records'
    return bundle, ''


def load_from_disk(path: str | Path | None = None) -> tuple[dict | None, str]:
    """This release's shipped recommended set. Returns (bundle, error)."""
    bundle_path = Path(path) if path else GIT_BUNDLE_PATH
    if not bundle_path.exists():
        return None, f'no shipped bundle at {bundle_path}'
    try:
        with open(bundle_path) as fh:
            payload = json.load(fh)
    except Exception as exc:
        return None, f'could not read {bundle_path}: {exc}'
    bundle = unwrap_envelope(payload)
    if bundle is None:
        return None, f'{bundle_path} carried no records'
    return bundle, ''


def get_bundle(name: str = 'init', *, offline: bool = False,
               path: str | Path | None = None) -> tuple[dict | None, str, str]:
    """A recommended set: HQ first, the shipped copy second.

    Returns (bundle, source, error). ``source`` is 'wchq' or 'disk'.
    An error is returned only when neither source could supply one.
    """
    if not offline:
        bundle, err = fetch_from_hq(name)
        if bundle is not None:
            return bundle, 'wchq', ''
        logger.info('[INIT_BUNDLE] %s — falling back to the shipped copy', err)

    bundle, disk_err = load_from_disk(path)
    if bundle is not None:
        # The shipped file is the whole init set; a named bundle is only its own parts. Asking
        # for 'reports' loaded every Setting too, authoritatively.
        parts = DISK_PARTS.get(name)
        if parts is not None:
            bundle = {k: v for k, v in bundle.items() if k in parts}
        purposes = DISK_SETTINGS.get(name)
        if purposes is not None and isinstance(bundle.get('settings'), list):
            bundle['settings'] = [s for s in bundle['settings']
                                  if isinstance(s, dict) and s.get('purpose') in purposes]
        return bundle, 'disk', ''
    return None, '', disk_err


# ----------------------------------------------------------------- loading


# These bundles are authored once at WC_HQ and distributed, so every installation
# derives or receives the same uuid for the same record — uuid is the identity.
# (For data two systems created independently, a natural key is required instead;
# apps/core/services/record_import.py carries the scar that says why.)
BUNDLE_PARTS = (
    # bundle key      model label           the recommended set is the authority
    ('gl_accounts',   'accounts.GlAccount'),
    ('settings',      'core.Setting'),
    ('reports',       'core.Report'),
)

#: The parts of the shipped init file that each named bundle is (None: all of it).
DISK_PARTS = {'reports': {'reports'}, 'settings': {'settings'}, 'gls': {'gl_accounts', 'settings'}}
#: And of its Settings, the ones a named bundle is. The gls bundle is the chart and the posting-role
#: map, which the company profile holds; from the shipped file it was every Setting, each role's
#: access among them, merged in whenever a role map was found missing while the server ran.
DISK_SETTINGS = {'gls': ('wc:company_profile',)}


def load_bundle(bundle: dict, *, dry_run: bool = False) -> dict[str, Any]:
    """Load a recommended set. Baseline merge — the owner's values stand.

    The chart goes in before the reports and the role map that point into it,
    which is why BUNDLE_PARTS is ordered.
    """
    from django.apps import apps as dj_apps
    from apps.core.services.record_import import import_records

    result: dict[str, Any] = {'errors': []}
    for key, model_label in BUNDLE_PARTS:
        records = bundle.get(key) or []
        if records and key == 'gl_accounts' and dj_apps.get_model(model_label).objects.exists():
            # A chart loads into a new database only, as install_chart does: journals name
            # accounts by code, so a chart is changed account by account, never reloaded.
            result[key] = {'created': 0, 'updated': 0}
            result['errors'].append(
                'This database already has a chart of accounts; the bundle\'s chart was not loaded. '
                'Change accounts in the chart and posting roles in the company profile '
                '(config.gl_defaults).')
            continue
        part = import_records(
            model_label, records,
            match_on=('uuid',),
            authoritative=True,      # the recommended set owns foundational records
            dry_run=dry_run,
        )
        result[key] = {'created': part['created'], 'updated': part['updated']}
        result['errors'].extend(part['errors'])
    return result


# ------------------------------------------------------------- self-healing

# One installation asks HQ once per definition set per process. A missing
# definition is asked about; it is not polled.
_asked: set[str] = set()


def reset_asked(kind: str | None = None) -> None:
    """Forget that we already asked — for tests and for an explicit re-check."""
    if kind is None:
        _asked.clear()
    else:
        _asked.discard(kind)


def is_defined(kind: str) -> bool:
    from apps.core.services.bundle_catalogue import DEFINITION_BUNDLES

    entry = DEFINITION_BUNDLES.get(kind)
    if entry is None:
        raise ValueError(
            f'Unknown definition set "{kind}". '
            f'Known: {", ".join(sorted(DEFINITION_BUNDLES))}.')
    try:
        return entry[1]()
    except Exception as exc:  # a check that cannot run is not a definition
        logger.debug('[INIT_BUNDLE] check for %s failed: %s', kind, exc)
        return False


def ensure_defined(kind: str, *, force: bool = False) -> bool:
    """Make sure this installation has ``kind`` defined.

    If it does, nothing happens. If it does not, load the part of this release's
    shipped copy that carries it, and check again. Returns whether ``kind`` is
    defined when this returns.

    Nothing is fetched here: this runs with no person asking, in the middle of
    someone's request, and what it loads becomes definitions (bundle door review
    B10). WC_HQ's current set is fetched when a person asks for it: db_init at the
    shell, or a superuser at the settings bootstrap.

    This never raises. A caller that truly cannot proceed without the
    definition says so itself, naming the specific thing it needed.
    """
    from apps.core.services.bundle_catalogue import DEFINITION_BUNDLES

    if is_defined(kind):
        return True
    if kind in _asked and not force:
        return False
    _asked.add(kind)

    bundle_name = DEFINITION_BUNDLES[kind][0]
    bundle, source, err = get_bundle(bundle_name, offline=True)
    if bundle is None:
        logger.warning(
            '[INIT_BUNDLE] %s is not defined and the "%s" bundle could not be '
            'obtained: %s', kind, bundle_name, err)
        return False

    from apps.core.services import bundle_import
    result = bundle_import.run(bundle_name, bundle, source=source)
    logger.info(
        '[INIT_BUNDLE] %s was not defined — loaded bundle "%s" from %s '
        '(settings +%s, gl_accounts +%s, reports +%s)',
        kind, bundle_name, source,
        result['settings']['created'], result['gl_accounts']['created'],
        result['reports']['created'])

    return is_defined(kind)
