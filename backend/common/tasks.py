from django.apps import apps
from django.db import transaction
from django.utils import timezone
from pathlib import Path
import logging
import subprocess
import os

logger = logging.getLogger(__name__)

from .models import BaseModel
from .stats_mixin import StatsMixin
from .relationship_stats_mixin import RelationshipStatsMixin

def refresh_keywords_task(limit: int = 500):
    """Rebuild the search keywords of records whose keywords are marked pending, ``limit`` a run.

    One record at a time, its row locked while it is read and written: a save made meanwhile is
    neither lost nor overwritten, and a row someone else holds waits for the next run. Only
    refs.keywords and the pending mark change. A model or record that fails does not stop the
    others; the run then ends in an error that names them.
    """
    started = timezone.now()
    processed, failed = 0, []
    for model in apps.get_models():
        if not issubclass(model, BaseModel) or model._meta.proxy:    # a proxy's rows are its base's
            continue
        pending = model._default_manager.filter(metadata__flags__keywords_pending=True).order_by('pk')
        try:
            with transaction.atomic():      # a table that cannot be read spoils no other's
                pks = list(pending.values_list('pk', flat=True))
            for pk in pks:
                if processed >= limit:
                    break
                try:
                    processed += _refresh_keywords_of(model, pk)
                except Exception as exc:  # noqa: BLE001 - raised below, with the rest
                    failed.append(f'{model._meta.label} {pk}: {exc}')
        except Exception as exc:  # noqa: BLE001 - raised below, with the rest
            failed.append(f'{model._meta.label}: {exc}')
    if failed:
        raise RuntimeError(f'keywords refreshed on {processed} records; {len(failed)} failed: '
                           + '; '.join(failed[:10]))
    return {'processed': processed, 'duration': (timezone.now() - started).total_seconds()}


def _refresh_keywords_of(model, pk) -> int:
    """1 when the record was refreshed, 0 when its row is locked or gone."""
    from apps.core.services.record_keywords import build_keywords_for_record
    with transaction.atomic():
        row = (model._default_manager.select_for_update(skip_locked=True, of=('self',))
               .filter(pk=pk).values('refs', 'metadata').first())
        if row is None:
            return 0
        keywords = build_keywords_for_record(model.__name__.lower(), pk)
        if not keywords:      # every record has at least its uuid: the builder failed and logged why
            raise ValueError('no keywords could be built')
        metadata = row['metadata']
        metadata.setdefault('flags', {})['keywords_pending'] = False
        metadata.setdefault('versioning', {})['keywords_dt_refreshed'] = int(timezone.now().timestamp() * 1000)
        model._default_manager.filter(pk=pk).update(
            refs={**(row['refs'] or {}), 'keywords': keywords}, metadata=metadata)
    return 1


def recompute_relationship_counts(limit: int = 5000, batch_size: int = 500):
    """Recompute denormalized relationship counts for models using RelationshipStatsMixin.

    Strategy:
      - Iterate over RelationshipStatsMixin subclasses (e.g., OrgBase).
      - For each object, derive counts from its relations JSON (if present) or skip if large.
      - Update only when counts actually change to avoid write churn.

    NOTE: This task assumes a 'relations' JSON with keys 'parents','children','linked_ids'.
    Adjust logic when dedicated relationship tables are introduced.
    """
    processed = 0
    updated = 0
    started = timezone.now()
    for model in apps.get_models():
        if not issubclass(model, RelationshipStatsMixin) or model is BaseModel:
            continue
        rel_qs = model.objects.all().only('id', 'relationship_stats')  # type: ignore[attr-defined]
        for obj in rel_qs.iterator(chunk_size=batch_size):
            if processed >= limit:
                return {'processed': processed, 'updated': updated, 'duration': (timezone.now() - started).total_seconds()}
            processed += 1
            relations = getattr(obj, 'relations', None)
            counts = {}
            if isinstance(relations, dict):
                counts['parents'] = len(relations.get('parents', []) or [])
                counts['children'] = len(relations.get('children', []) or [])
                counts['linked'] = len(relations.get('linked_ids', []) or [])
            current = getattr(obj, 'relationship_stats', {}) or {}
            cur_counts = current.get('counts', {}) if isinstance(current, dict) else {}
            if counts and counts != cur_counts:
                obj.set_relation_count('parents', counts['parents'])  # type: ignore[attr-defined]
                obj.set_relation_count('children', counts['children'])  # type: ignore[attr-defined]
                obj.set_relation_count('linked', counts['linked'])  # type: ignore[attr-defined]
                obj.save(update_fields=['relationship_stats'])
                updated += 1
    return {'processed': processed, 'updated': updated, 'duration': (timezone.now() - started).total_seconds()}

def recompute_basic_stats(limit: int = 5000, batch_size: int = 500):
    """Example aggregation task to backfill or sanity-sync StatsMixin data.

    Currently placeholder: scans StatsMixin subclasses and ensures required containers
    exist, optionally could recompute derived averages from authoritative sources.
    Extend by injecting domain calculators (e.g., sales totals from transaction lines).
    """
    processed = 0
    normalized = 0
    started = timezone.now()
    for model in apps.get_models():
        if not issubclass(model, StatsMixin) or model is BaseModel:
            continue
        qs = model.objects.all().only('id')  # lean load
        for obj in qs.iterator(chunk_size=batch_size):
            if processed >= limit:
                return {'processed': processed, 'normalized': normalized, 'duration': (timezone.now() - started).total_seconds()}
            processed += 1
            stats = getattr(obj, 'stats', None)
            changed = False
            if not isinstance(stats, dict):
                stats = {}
                changed = True
            for key in ('counts', 'values', 'series', 'last'):
                if key not in stats:
                    stats[key] = {} if key != 'series' else {}
                    changed = True
            if changed:
                obj.stats = stats  # type: ignore[attr-defined]
                obj.save(update_fields=['stats'])
                normalized += 1
    return {'processed': processed, 'normalized': normalized, 'duration': (timezone.now() - started).total_seconds()}

def refresh_model_registry_docs():
    """Regenerate registry README/JSON/CSV and docs_index.json.

    Runs the generator scripts using the project's ./bin/python if present,
    otherwise falls back to system python3.
    """
    root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    python = str(root / 'bin' / 'python') if (root / 'bin' / 'python').exists() else 'python3'
    gen_readme = [python, str(root / 'Scripts' / 'gen_model_registry_readme.py')]
    gen_index = [python, str(root / 'Scripts' / 'gen_docs_index.py')]
    out = {}
    try:
        r1 = subprocess.run(gen_readme, cwd=str(root), env=env, capture_output=True, text=True, timeout=120)
        out['gen_model_registry_readme'] = {'code': r1.returncode, 'stdout': r1.stdout, 'stderr': r1.stderr}
    except Exception as e:
        out['gen_model_registry_readme'] = {'error': str(e)}
    try:
        r2 = subprocess.run(gen_index, cwd=str(root), env=env, capture_output=True, text=True, timeout=120)
        out['gen_docs_index'] = {'code': r2.returncode, 'stdout': r2.stdout, 'stderr': r2.stderr}
    except Exception as e:
        out['gen_docs_index'] = {'error': str(e)}
    return out

def docs_staleness_reminder(days: int = 3):
    """Emit a periodic reminder to review docs and registry for staleness.

    In a more advanced setup this could create a Ticket/Notification or post to Slack.
    For now, it logs a notice which will surface in worker logs/monitoring.
    """
    logger.info("Reminder: review project READMEs and MODEL_REGISTRY for freshness (every %d days)", days)
    return {'reminder': True, 'period_days': days}
