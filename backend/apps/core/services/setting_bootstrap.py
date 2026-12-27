"""Settings bootstrap — fetch or import Settings when health check fails.

Two sources:
    1. Git bundle — user pulls settings-bundle.json from repo, uploads it
    2. WC_HQ API — fetch from webclerk.com/wcapi/settings-bundle/

WC_HQ API requires an Athena token. The URL is always webclerk.com/... —
webclerk.com IS the path, not a parameter. No token, no fetch.

Usage (an import is recorded through apps/core/services/bundle_import.py):
    from apps.core.services import bundle_import
    from apps.core.services.setting_bootstrap import fetch_from_wchq

    # From a local file (git pull)
    result = bundle_import.run('settings', bundle_data, source='file', load='settings')

    # From WC_HQ (requires Athena token)
    result = fetch_from_wchq(athena_token)
"""
from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger(__name__)

WCHQ_SETTINGS_URL = 'https://webclerk.com/wcapi/settings-bundle/'


def _is_foundational(record) -> bool:
    """Check if a DB record is marked as foundational (from init bundle)."""
    meta = getattr(record, 'metadata', None) or {}
    return bool(meta.get('foundational'))


def import_settings_bundle(
    bundle_data: dict | list,
    force_foundational: bool = False,
    force_replace: bool = False,
    operators_own: bool = False,
) -> dict[str, Any]:
    """Import a settings bundle — create or update Setting records.

    The loop lives in apps/core/services/record_import.py, which every importer
    now shares. This keeps the Setting-specific entry point and its argument
    names, because callers and commands use them.

    force_replace: REPLACE existing config/metadata/refs instead of baseline
        merging. For restoring corrupted Settings from a known-good copy.
        Requires double confirmation at the command level. `prefs` is NEVER
        replaced — the user's sovereign space — in any mode.
    """
    from apps.core.services.record_import import import_records

    if isinstance(bundle_data, dict):
        records = bundle_data.get('settings', bundle_data.get('records', []))
    else:
        records = bundle_data

    if not isinstance(records, list):
        return {'created': 0, 'updated': 0, 'replaced': 0, 'protected': 0,
                'errors': ['bundle_data must contain a list of records']}

    return import_records(
        'core.Setting', records,
        match_on=('uuid',),
        authoritative=force_foundational,
        replace=force_replace,
        operators_own=operators_own,
    )


def fetch_from_wchq(athena_token: str) -> dict[str, Any]:
    """Fetch settings bundle from webclerk.com/wcapi/settings-bundle/.

    Requires a valid Athena token. No token = no fetch.
    webclerk.com IS the path — not configurable, not parameterized.
    It comes through the WC_HQ Connection (Bill, 2026-12-26, Q688): WC_HQ is not asked unless that
    Connection is here, active and this database's own. A pull never makes it or makes it active.

    Returns: {success: bool, created: int, updated: int, errors: [str]}
    """
    import requests

    if not athena_token:
        return {
            'success': False,
            'created': 0, 'updated': 0,
            'errors': ['Athena token required to fetch from WC_HQ'],
        }

    from apps.core.services.alice_connections import HQ_CONNECTION_IDA, hq_connection
    from apps.sync.services.connections import ConnectionNotOwned, require_own
    conn = hq_connection()
    if conn is None:
        why = (f'There is no WC_HQ Connection ({HQ_CONNECTION_IDA}), and settings from WC_HQ come only through it. '
               f'Run manage.py seed_connections --only {HQ_CONNECTION_IDA}, then fetch again.')
    elif conn.status != 'active' or not conn.is_active:
        state = f'its status is {conn.status or "blank"}' if conn.status != 'active' else 'is_active is not ticked'
        why = (f'The WC_HQ Connection ({conn.pk}, {conn.name}) is switched off: {state}, and settings from WC_HQ come '
               f'only through it. If this company wants them, set its status to active, tick is_active and save, '
               f'then fetch again.')
    else:
        try:
            require_own(conn)
            why = ''
        except ConnectionNotOwned as e:
            why = str(e)
    if why:
        return {'success': False, 'created': 0, 'updated': 0, 'errors': [why]}

    try:
        resp = requests.get(
            WCHQ_SETTINGS_URL,
            headers={
                'Authorization': f'Athena {athena_token}',
                'Accept': 'application/json',
            },
            timeout=30,
            allow_redirects=False,          # the token goes to webclerk.com and nowhere it points
            stream=True,
        )

        if resp.status_code == 401:
            return {
                'success': False,
                'created': 0, 'updated': 0,
                'errors': ['Athena token rejected by WC_HQ — unauthorized'],
            }

        if resp.status_code == 403:
            return {
                'success': False,
                'created': 0, 'updated': 0,
                'errors': ['Athena token valid but access denied — check permissions'],
            }

        if resp.status_code != 200:
            return {
                'success': False,
                'created': 0, 'updated': 0,
                'errors': [f'WC_HQ returned status {resp.status_code}'],
            }

        from apps.core.services.installation_init import LARGEST_BUNDLE
        raw = resp.raw.read(LARGEST_BUNDLE + 1, decode_content=True)
        if len(raw) > LARGEST_BUNDLE:
            return {'success': False, 'created': 0, 'updated': 0,
                    'errors': [f'WC_HQ answered with more than {LARGEST_BUNDLE // (1024 * 1024)} MB; not loaded']}
        bundle_data = json.loads(raw.decode('utf-8'))
        from apps.core.services import bundle_import
        from apps.core.services.bundle_authority import AuthorityRefused
        try:
            result = bundle_import.run('settings', bundle_data, source='wchq', load='settings', whole=True,
                                       connection=conn)
        except AuthorityRefused as refused:
            return {'success': False, 'created': 0, 'updated': 0, 'errors': refused.wrong}
        result['success'] = not result['errors']
        return result

    except requests.ConnectionError:
        return {
            'success': False,
            'created': 0, 'updated': 0,
            'errors': ['Cannot reach webclerk.com — check network connection'],
        }
    except Exception as e:
        logger.exception('settings_bootstrap: WC_HQ fetch failed')
        return {
            'success': False,
            'created': 0, 'updated': 0,
            'errors': [f'WC_HQ fetch failed: {e}'],
        }
