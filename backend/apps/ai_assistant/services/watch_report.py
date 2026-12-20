"""How Alice's nightly watches (accounting, inventory) report what they find.

Bill, 2026-12-20: "we should never have an artifical gap like this. Users can be very creative, we do
not limit or police that. Our obligation is to account and balance it." So a watch reads every record,
says the full count, and names every record it found: one report each while they are few, one report
listing them all when they are many. A check that fails is reported as failed and the rest still run.
"""
from __future__ import annotations

import logging

from django.db import transaction
from django.utils import timezone

logger = logging.getLogger('alice.watch')

#: More findings of one kind than this make one report that lists them all.
REPORT_EACH_UP_TO = 25
#: How many records are read at a time.
BATCH = 500


def this_week() -> str:
    return timezone.now().strftime('%Y-%W')


def observe(category, model_name, message, detail='', record_id=None, dedup_key='', priority=0) -> bool:
    """Create an AliceObservation unless an open one carries the same dedup_key. True when made."""
    from apps.ai_assistant.models.alice import AliceObservation
    if dedup_key and AliceObservation.objects.filter(dedup_key=dedup_key, resolved=False).exists():
        return False
    AliceObservation.objects.create(
        category=category, source='alice', priority=priority, message=message, detail=detail,
        target_model=model_name, record_id=record_id, dedup_key=dedup_key)
    return True


def observe_all(found: list, kind: str, summary: str, *, note: str = '') -> int:
    """Report every finding (each the arguments of ``observe``); returns how many reports were made.
    ``summary`` is the one report's message when there are many: "{n} items …"."""
    if len(found) <= REPORT_EACH_UP_TO:
        return sum(observe(**one) for one in found)
    return int(observe(
        category=found[0]['category'], model_name=found[0]['model_name'],
        message=summary.format(n=len(found)),
        detail='\n'.join([*([note] if note else []), *(one['message'] for one in found)]),
        dedup_key=f'{kind}_all_{this_week()}', priority=max(one['priority'] for one in found)))


def run_checks(name: str, checks: dict) -> dict:
    """Run each check; one that fails is reported, and does not stop the ones after it."""
    results = {}
    for key, check in checks.items():
        try:
            with transaction.atomic():
                results[key] = check()
        except Exception as e:
            logger.exception('%s check %s failed', name, key)
            results[key] = {'error': str(e), 'observations': int(observe(
                category='alert', model_name='', priority=2, dedup_key=f'watch_failed_{name}_{key}',
                message=f"Alice's {name} check '{key}' failed, so nothing it looks for is being reported",
                detail=f'{type(e).__name__}: {e}'))}
    logger.info('%s watchdog complete: %d observations created', name,
                sum(r.get('observations', 0) for r in results.values()))
    return results
