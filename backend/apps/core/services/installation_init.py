"""Installation init — how an installation gets what it has not been given.

An installation that has no report definitions, no chart of accounts, or no
GL role map is not broken and must not be told that it is. It loads what it is
missing from the copy shipped with its code and carries on (Bill, 2026-12-26,
Q688). Only when no shipped copy is on disk is there anything to report.

    1. init-bundle.json the *shipped* recommendation — this release's copy on disk
    2. the installation what the owner has since decided — never overwritten

Loading is a baseline merge on uuid: missing records and missing keys are
added, existing values are left exactly as the owner set them. It can fill a
default the owner never had. It can never change one they chose.

Nothing here asks WC_HQ. New definitions come when an admin pulls them
(setting_bootstrap.fetch_from_wchq). Which bundle carries which definition set
is declared once, in apps/core/services/bundle_catalogue.py.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# This release's shipped copy — backend/init-bundle.json.
GIT_BUNDLE_PATH = Path(__file__).resolve().parents[3] / 'init-bundle.json'

#: The most a bundle from WC_HQ may weigh (setting_bootstrap.fetch_from_wchq). The shipped init set
#: is under 4 MB.
LARGEST_BUNDLE = 16 * 1024 * 1024


# ----------------------------------------------------------------- reading


def unwrap_envelope(payload: Any) -> dict | None:
    """A bundle, whether or not it arrived inside the API envelope.

    Every WC3 JSON endpoint answers ``{status, error, code, message, data}``,
    so a file saved from one is nested under ``data``. The shipped file is not.
    Accept both and return the bundle itself.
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


def get_bundle(name: str = 'init', *, path: str | Path | None = None) -> tuple[dict | None, str]:
    """A named recommended set, out of this release's shipped copy. Returns (bundle, error)."""
    bundle, err = load_from_disk(path)
    if bundle is None:
        return None, err
    # The shipped file is the whole init set; a named bundle is only its own parts. Asking
    # for 'reports' loaded every Setting too, authoritatively.
    parts = DISK_PARTS.get(name)
    if parts is not None:
        bundle = {k: v for k, v in bundle.items() if k in parts}
    purposes = DISK_SETTINGS.get(name)
    if purposes is not None and isinstance(bundle.get('settings'), list):
        bundle['settings'] = [s for s in bundle['settings']
                              if isinstance(s, dict) and s.get('purpose') in purposes]
    return bundle, ''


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

# The definition sets this process has already tried to load from the shipped copy.
# A set still missing after that is not tried again at every request.
_asked: set[str] = set()


def reset_asked(kind: str | None = None) -> None:
    """Forget what was tried — for tests and for an explicit re-check."""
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
    B10). WC_HQ's current settings are fetched when a superuser asks for them, at the
    settings bootstrap.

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
    bundle, err = get_bundle(bundle_name)
    if bundle is None:
        logger.warning(
            '[INIT_BUNDLE] %s is not defined and the shipped "%s" bundle could not be '
            'read: %s', kind, bundle_name, err)
        return False

    from apps.core.services import bundle_import
    result = bundle_import.run(bundle_name, bundle, source='disk')
    logger.info(
        '[INIT_BUNDLE] %s was not defined — loaded the shipped bundle "%s" '
        '(settings +%s, gl_accounts +%s, reports +%s)',
        kind, bundle_name,
        result['settings']['created'], result['gl_accounts']['created'],
        result['reports']['created'])

    return is_defined(kind)
