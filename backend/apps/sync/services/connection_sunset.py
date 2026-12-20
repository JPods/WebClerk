"""Connections past their end date (security policy §6: "Nightly check flags Connections past sunset
date. Expired Connections are disabled automatically ... Owner notified to renew or confirm removal").

The end date is config.sunset (or config.sunset_date): an ISO 8601 date or time, or epoch ms. A
date alone counts through that day, UTC. Nothing is switched off without telling the owner (Bill,
2026-12-18, Q358): the switching off and the Action to the system administrator are one
transaction, and with no administrator to tell, the Connection stays on and the log says so.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from django.db import transaction

logger = logging.getLogger(__name__)

PURPOSE = 'connection-expired'


def ends(connection) -> Optional[datetime]:
    """When the Connection ends; None with no end date; ValueError for one that cannot be read."""
    config = connection.config if isinstance(connection.config, dict) else {}
    value = config.get('sunset') or config.get('sunset_date')
    if not value:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return datetime.fromtimestamp(value / 1000, tz=timezone.utc)
    text = str(value).strip()
    when = datetime.fromisoformat(text.replace('Z', '+00:00'))
    if len(text) == 10:
        when += timedelta(days=1)
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def audit(now: Optional[datetime] = None) -> Dict[str, list]:
    """The Connections that are on, by their end date: expired, no_sunset, unreadable, current."""
    from apps.sync.models import Connection
    now = now or datetime.now(timezone.utc)
    out: Dict[str, list] = {'expired': [], 'no_sunset': [], 'unreadable': [], 'current': []}
    for connection in Connection.objects.filter(is_active=True).order_by('pk'):
        try:
            end = ends(connection)
        except (ValueError, OverflowError, OSError):
            out['unreadable'].append(connection)
            continue
        out['no_sunset' if end is None else 'expired' if end <= now else 'current'].append(connection)
    return out


def run() -> Dict[str, Any]:
    """Nightly: switch off what has expired and tell the system administrator, together."""
    from apps.core.models import Action
    from apps.core.services import select_lists, system_admin
    found = audit()
    for connection in found['unreadable']:
        logger.warning('connection_sunset: Connection %s (%s) has an end date that cannot be read; left on',
                       connection.pk, connection.name)
    counts = {'no_sunset': len(found['no_sunset']), 'unreadable': len(found['unreadable'])}
    expired = found['expired']
    if not expired:
        return {'switched_off': [], 'action': None, **counts}
    admin = system_admin.current()
    if admin is None:
        logger.warning('connection_sunset: %d expired Connection(s) left on: no system administrator to tell',
                       len(expired))
        return {'switched_off': [], 'action': None, **counts}
    lines = '\n'.join(f'- {c.name} (Connection {c.pk}), ended {ends(c):%Y-%m-%d %H:%M} UTC' for c in expired)
    with transaction.atomic():
        for connection in expired:
            connection.is_active = False
            connection.save(update_fields=['is_active', 'dt_modified', 'version'])
        if select_lists.unlisted('action', {'purpose': PURPOSE}):
            select_lists.add_value('action', 'purpose', PURPOSE, label='Connection expired')
        action = Action(
            purpose=PURPOSE, status='open', priority=2, assigned_to=[{'id': admin['id']}],
            action={'en': f'{len(expired)} Connection(s) past their end date were switched off'},
            description={'en': (
                f'{lines}\n\nNothing is sent or received over them now. To renew one, set a later '
                'config.sunset on the Connection and turn is_active on. If it is no longer needed, '
                'leave it off. Close this when settled.')},
            refs={'alice': {'source': PURPOSE, 'connections': [c.pk for c in expired]}})
        action.save()
    return {'switched_off': [c.pk for c in expired], 'action': action.pk, **counts}
