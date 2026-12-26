"""Importing a bundle keeps one record of it (Bill, 2026-10-29).

Every bundle loaded into this installation — the init set, a settings bundle, from WC_HQ, the
shipped copy or a file someone uploads — becomes:

    a Bundle row     sync_bundle, purpose bundle-import: status pending → completed | defects,
                     response = {source, counts, defects}
    its file         WORK_DIR/bundles/general/incoming/<status>/<bundle id>.json, moved with
                     the status, so the folder a bundle sits in says where it stands
    one Log row      audit / bundle_import, pointing at the Bundle row

The Bundle row's status is the flag: a record the import refused is not logged one by one, the
defects list on the row is the detail. Once they are resolved, rerun(bundle_id) loads the same
file again. Alice looks each day (escalate): defects still unresolved after the company's
action_delay days become one Action to the system administrator (company profile
config.system_admin = {name, id, action_delay}).
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any, Callable

logger = logging.getLogger(__name__)

PURPOSE = 'bundle-import'
DEFECTS_PURPOSE = 'bundle-defects'
SHOWN = 20                       # defects written into the Action; the Bundle row has them all


def _loaders() -> dict[str, Callable[..., dict]]:
    """recommended: a set authored at WC_HQ — settings, chart and reports (init, gls, reports,
    settings). settings: a settings file someone supplies, merged or replaced. chart: a chart
    of accounts file (apps/accounts/charts/), into a new database only."""
    from apps.accounts.services.chart import install
    from apps.core.services.installation_init import load_bundle
    from apps.core.services.setting_bootstrap import import_settings_bundle
    return {'recommended': load_bundle, 'settings': import_settings_bundle, 'chart': install}


def run(name: str, bundle: dict | list, *, source: str, load: str = 'recommended',
        whole: bool = False, operators_own: bool = False, connection=None, **options) -> dict[str, Any]:
    """Load bundle `name` with loader `load` and keep the record of it. Returns the loader's
    result with bundle_id. options go to the loader (force_replace, …).

    ``whole``: all or nothing. One record refused, and nothing of the file is kept (a file that
    arrives over a route; bundle door review B9).

    ``operators_own``: the file is the operator's own, loaded at the shell (a restore of this
    installation's settings from its backup). Every other bundle is held to what a file may bring
    (bundle_authority.refuse_authority): no role access, hook points or hooks but the shipped ones.

    ``connection``: the one it came over, for what an admin pulled from WC_HQ. The shipped set, an
    upload and a file at the shell came over none, and an import makes and switches on none (Q688)."""
    from apps.sync.models.bundle import Bundle
    if load not in _loaders():
        raise ValueError(f'a bundle loads as one of {", ".join(_loaders())}, not {load!r}')
    record = Bundle.objects.create(
        connection=connection, direction='pull', purpose=PURPOSE,
        model_name=f'bundle_{name}', status='pending',
        size=len(json.dumps(bundle, default=str)),
        config={'source': source, 'load': load, 'options': options, 'whole': whole,
                'operators_own': operators_own},
    )
    record.save_payload_to_disk(bundle)
    return _load(record, bundle)


def rerun(bundle_id: int) -> dict[str, Any]:
    """Load a bundle already recorded again — after its defects are resolved."""
    from apps.sync.models.bundle import Bundle
    record = Bundle.objects.get(pk=bundle_id, purpose=PURPOSE)
    bundle = record.get_payload()
    if bundle is None:
        raise ValueError(f'bundle {bundle_id} has no file to load')
    return _load(record, bundle)


def _load(record, bundle) -> dict[str, Any]:
    from apps.core.models.log import Log
    name = record.model_name.removeprefix('bundle_')
    config = dict(record.config or {})
    started = time.monotonic()
    try:
        if not config.get('operators_own'):
            from apps.core.services.bundle_authority import refuse_authority_in
            refuse_authority_in(bundle)
        result = _whole_or_not(config, bundle)
    except Exception as exc:                       # recorded as the defect it is, then raised
        result = {'errors': [f'the import stopped: {type(exc).__name__}: {exc}']}
        _close(record, config, result, started, name)
        raise
    _close(record, config, result, started, name)
    logger.info('bundle_import %s #%s: %s, %d defect(s)', name, record.pk, record.status,
                len(result.get('errors') or []))
    Log.write('audit', PURPOSE, model_name='sync_bundle', record_id=record.pk,
              name=record.model_name,
              details={'status': record.status, **(record.response or {}),
                       'defects': len(result.get('errors') or [])})
    return {**result, 'bundle_id': record.pk}


def _whole_or_not(config: dict, bundle) -> dict[str, Any]:
    from django.db import transaction
    loader, options = _loaders()[config['load']], dict(config.get('options') or {})
    if config.get('operators_own') and config['load'] == 'settings':
        options['operators_own'] = True         # record_import asks the same rule of each Setting
    if not config.get('whole'):
        return loader(bundle, **options)
    with transaction.atomic():
        result = loader(bundle, **options)
        if result.get('errors'):
            transaction.set_rollback(True)
            kept = {k: (0 if isinstance(v, int) and not isinstance(v, bool) else v) for k, v in result.items()}
            return {**kept, 'errors': [*result['errors'], 'Nothing of this file was loaded: correct what is '
                                       'listed and load it again.']}
    return result


def _close(record, config, result, started, name) -> None:
    from apps.sync.services import bundle_storage
    defects = list(result.get('errors') or [])
    record.status = 'defects' if defects else 'complete'
    path = bundle_storage.move(record.pk, record.model_name, record.direction, record.status)
    if path:
        config['payload_path'] = path
    record.config = config
    record.response = {'source': config.get('source'),
                       'counts': {k: v for k, v in result.items() if k != 'errors'},
                       'defects': defects}
    record.dt_processed = int(time.time() * 1000)
    record.duration = int((time.monotonic() - started) * 1000)
    record.save(update_fields=['status', 'config', 'response', 'dt_processed', 'duration',
                               'dt_modified', 'version'])


def escalate(*, now_ms: int | None = None) -> list[int]:
    """Alice, daily: each bundle still in defects action_delay days after it was loaded, and not
    yet escalated, becomes one Action to the system administrator. Returns the bundle ids."""
    from apps.core.services import system_admin
    from apps.sync.models.bundle import Bundle
    now_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    unresolved = (Bundle.objects.filter(purpose=PURPOSE, status='defects')
                  .exclude(config__has_key='escalated_action'))
    if not unresolved.exists():
        return []
    admin = system_admin.current()
    if admin is None:
        logger.warning('bundle_import: %d bundle(s) unresolved and no system administrator',
                       unresolved.count())
        return []
    stale = unresolved.filter(
        dt_processed__lte=now_ms - admin['action_delay'] * 86_400_000).order_by('id')
    done = []
    for record in stale:
        action = _tell(record, admin)
        record.config = {**(record.config or {}), 'escalated_action': action.pk}
        record.save(update_fields=['config', 'dt_modified', 'version'])
        done.append(record.pk)
    return done


def _tell(record, admin: dict):
    from apps.core.models import Action
    from apps.core.services import select_lists
    name = record.model_name.removeprefix('bundle_')
    defects = (record.response or {}).get('defects') or []
    path = (record.config or {}).get('payload_path')
    if select_lists.unlisted('action', {'purpose': DEFECTS_PURPOSE}):
        select_lists.add_value('action', 'purpose', DEFECTS_PURPOSE, label='Bundle defects')
    shown = '\n'.join(f'- {d}' for d in defects[:SHOWN])
    more = f'\n… and {len(defects) - SHOWN} more on the bundle record.' if len(defects) > SHOWN else ''
    action = Action(
        purpose=DEFECTS_PURPOSE,
        action={'en': f'Resolve {len(defects)} defect(s) in the {name} bundle import (#{record.pk})'},
        description={'en': (
            f'Bundle #{record.pk} ({name}) loaded {admin["action_delay"]}+ days ago with {len(defects)} '
            f'record(s) refused, still unresolved. The file '
            f'is in WORK_DIR/{path or "bundles"}; the full list is the bundle record\'s response.'
            f'\n\n{shown}{more}\n\nWhen they are resolved, load it again: '
            f'python manage.py import_bundle --rerun {record.pk}')},
        status='open',
        priority=3,
        assigned_to=[{'id': admin['id']}],
        refs={'alice': {'source': PURPOSE, 'bundle_id': record.pk}},
    )
    action.save()
    return action
