from __future__ import annotations

import logging
from typing import Dict, Any, Optional

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from apps.transactions.services.inventory_pending_process import process_line_item_pending as process_pending_inventory

logger = logging.getLogger('inventory')

# =============================================================================
# Adaptive Delay Configuration
# =============================================================================
# These can be overridden in Django settings

INVENTORY_CLEAR_BASE_DELAY = getattr(settings, 'INVENTORY_CLEAR_BASE_DELAY', 5)
INVENTORY_CLEAR_MAX_DELAY = getattr(settings, 'INVENTORY_CLEAR_MAX_DELAY', 120)
INVENTORY_CLEAR_DELAY_INCREMENT = getattr(settings, 'INVENTORY_CLEAR_DELAY_INCREMENT', 5)
INVENTORY_CLEAR_IDLE_CYCLES = getattr(settings, 'INVENTORY_CLEAR_IDLE_CYCLES', 5)
INVENTORY_CLEAR_STALE_TIMEOUT = getattr(settings, 'INVENTORY_CLEAR_STALE_TIMEOUT', 300)  # 5 minutes

# Cache keys for adaptive state
CACHE_KEY_DELAY = 'inventory_clear_current_delay'
CACHE_KEY_IDLE = 'inventory_clear_idle_count'
CACHE_KEY_LAST_PROCESS = 'inventory_clear_last_process_time'


def process_pending_inventory_task(limit: int = 200, dry_run: bool = False):
    """Celery wrapper around process_pending_inventory.

    Schedule via beat for periodic drain of pending adjustments.
    Example beat entry (settings):
        CELERY_BEAT_SCHEDULE = {
            'inventory-pending-drain': {
                'task': 'products.tasks.process_pending_inventory',
                'schedule': 60,  # every minute
                'args': [200, False]
            }
        }
    """
    return process_pending_inventory(limit=limit, dry_run=dry_run)


def get_adaptive_state() -> Dict[str, Any]:
    """Get the current adaptive delay state from cache."""
    return {
        'current_delay': cache.get(CACHE_KEY_DELAY, INVENTORY_CLEAR_BASE_DELAY),
        'idle_count': cache.get(CACHE_KEY_IDLE, 0),
        'last_process_time': cache.get(CACHE_KEY_LAST_PROCESS),
    }


def set_adaptive_state(current_delay: int, idle_count: int, last_process_time: Optional[float] = None):
    """Save the adaptive delay state to cache."""
    cache.set(CACHE_KEY_DELAY, current_delay, timeout=3600)
    cache.set(CACHE_KEY_IDLE, idle_count, timeout=3600)
    if last_process_time:
        cache.set(CACHE_KEY_LAST_PROCESS, last_process_time, timeout=3600)


def reset_adaptive_state():
    """Reset adaptive delay to base (for testing or manual intervention)."""
    set_adaptive_state(INVENTORY_CLEAR_BASE_DELAY, 0, timezone.now().timestamp())
    logger.info(f"[INVENTORY] Adaptive state reset to base delay {INVENTORY_CLEAR_BASE_DELAY}s")


#: The one open Action to the admins about stock changes that did not apply.
STUCK_KEY = 'stuck-stock'


def check_stale_inventory_records(older_than_s: Optional[int] = None) -> Dict[str, Any]:
    """The stock Pendings still not applied after ``older_than_s`` (INVENTORY_CLEAR_STALE_TIMEOUT when
    not said), told to the admins in one open Action: opened when there are some, rewritten when they
    are others, completed when none is left. A shortage (inventory-deficit) waits for goods, not for
    a lock, and is not counted."""
    from apps.core.models import Pending
    from apps.core.models.pending import INVENTORY_PURPOSES

    if older_than_s is None:
        older_than_s = INVENTORY_CLEAR_STALE_TIMEOUT
    now = int(timezone.now().timestamp() * 1000)
    stuck = Pending.objects.filter(model_name='item', purpose__in=INVENTORY_PURPOSES, dt_processed=0,
                                   dt_created__lte=now - older_than_s * 1000).order_by('dt_created', 'id')
    count = stuck.count()
    details = [{'pending_id': p.pk, 'item_id': p.record_id, 'purpose': p.purpose, 'name': p.name,
                'dt_created': p.dt_created, 'attempts': p.attempts} for p in stuck[:10]]
    if count:
        logger.error('[INVENTORY_STALE] %s stock change(s) not applied; oldest: %s', count, details[:5])
    _tell_stuck_stock(count, details)
    return {'stale_count': count, 'details': details}


def _tell_stuck_stock(count: int, details: list) -> None:
    from datetime import datetime, timezone as utc
    from apps.core.services.action_complete import completion
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    from apps.core.services.verbs import open_admin_action, open_admin_actions
    from apps.products.models import Item

    action = open_admin_actions(refs__stuck_stock__key=STUCK_KEY).order_by('id').first()
    as_system = Actor.system(source='inventory')
    if not count:
        if action is not None:
            save_record(as_system, {'id': action.pk, **completion()}, model_key='action')
        return
    facts = {'key': STUCK_KEY, 'count': count, 'pendings': [d['pending_id'] for d in details]}
    if action is not None and ((action.refs or {}).get('stuck_stock') or {}) == facts:
        return                                   # already says so; checked every 30 seconds
    names = dict(Item.objects.filter(pk__in={int(d['item_id']) for d in details if d['item_id']})
                 .values_list('pk', 'ida'))
    rows = '\n'.join(
        f"- Pending {d['pending_id']}, item {names.get(int(d['item_id'] or 0)) or d['item_id']}: {d['name']}, since "
        f"{datetime.fromtimestamp(d['dt_created'] / 1000, tz=utc.utc):%Y-%m-%d %H:%M} UTC" for d in details)
    title = f'{count} stock change(s) are saved but not applied'
    body = ('The documents were saved, but the items and their layers have not moved, so on hand is wrong for '
            'these items until each change applies. It is tried again by the background worker and at the next '
            'save of a document with lines. Check that the worker is running, and read the server log for the '
            f'Pending ids below.\n\n{rows}' + (f'\n- and {count - len(details)} more' if count > len(details) else ''))
    if action is None:
        open_admin_action(source='inventory', title=title, description=body, priority=1,
                          refs={'stuck_stock': facts})
    else:
        save_record(as_system, {'id': action.pk, 'action': {'en': title}, 'description': {'en': body},
                                'refs.stuck_stock': facts}, model_key='action')


def process_pending_inventory_adaptive(
    limit: int = 200,
    dry_run: bool = False,
    check_stale: bool = True,
) -> Dict[str, Any]:
    """
    Process pending inventory with adaptive delay logic.
    
    This function:
    1. Processes pending inventory records
    2. Adjusts the polling delay based on workload
    3. Checks for stale records that need attention
    
    Returns:
        Dict with processing results and next delay info
    """
    from apps.transactions.services.inventory_pending_process import process_line_item_pending
    
    # Get current adaptive state
    state = get_adaptive_state()
    current_delay = state['current_delay']
    idle_count = state['idle_count']
    
    # Process pending records
    try:
        result = process_line_item_pending(limit=limit, dry_run=dry_run)
        records_processed = result.get('processed', 0)
    except Exception as e:
        logger.error(f"[INVENTORY] Error processing pending records: {e}")
        records_processed = 0
        result = {'error': str(e)}
    
    # Check for stale records
    stale_info = {}
    if check_stale and not dry_run:
        try:
            stale_info = check_stale_inventory_records()
        except Exception as e:
            logger.error(f"[INVENTORY] Error checking stale records: {e}")
    
    # Adaptive delay logic
    if records_processed > 0:
        # Work done - reset to base delay
        new_delay = INVENTORY_CLEAR_BASE_DELAY
        new_idle_count = 0
        last_process_time = timezone.now().timestamp()
        logger.info(
            f"[INVENTORY] Processed {records_processed} records, "
            f"delay reset to {new_delay}s"
        )
    else:
        # No work - increment idle counter
        new_idle_count = idle_count + 1
        last_process_time = state.get('last_process_time')
        
        if new_idle_count >= INVENTORY_CLEAR_IDLE_CYCLES:
            # Time to back off
            new_delay = min(current_delay + INVENTORY_CLEAR_DELAY_INCREMENT, INVENTORY_CLEAR_MAX_DELAY)
            new_idle_count = 0
            logger.debug(
                f"[INVENTORY] Idle backoff after {INVENTORY_CLEAR_IDLE_CYCLES} cycles, "
                f"delay increased to {new_delay}s"
            )
        else:
            new_delay = current_delay
            logger.debug(
                f"[INVENTORY] No pending records, idle cycle {new_idle_count}/{INVENTORY_CLEAR_IDLE_CYCLES}, "
                f"delay stays at {new_delay}s"
            )
    
    # Save state
    set_adaptive_state(new_delay, new_idle_count, last_process_time)
    
    return {
        'processed': records_processed,
        'result': result,
        'previous_delay': current_delay,
        'next_delay': new_delay,
        'idle_count': new_idle_count,
        'stale_info': stale_info,
    }


# Celery task version (if using Celery)
try:
    from celery import shared_task
    
    @shared_task(bind=True)
    def process_pending_inventory_adaptive_task(self, limit: int = 200):
        """
        Celery task for adaptive inventory processing.

        Beat kicks this every 30 s. The task itself no longer self-reschedules
        to avoid duplicate chains and broken loops when the worker restarts.
        """
        # Let the dispatch helper know the worker is alive
        from apps.products.dispatch_pending import mark_worker_alive
        mark_worker_alive()

        result = process_pending_inventory_adaptive(limit=limit)
        return result
    
except ImportError:
    # Celery not installed - provide a no-op placeholder
    def process_pending_inventory_adaptive_task(limit: int = 200):
        """Celery not available - use management command instead."""
        return process_pending_inventory_adaptive(limit=limit)
