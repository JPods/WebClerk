"""The Connection Console: every bundle, both directions, pending and actioned (Bill, 2026-11-29).

Bill: "create a Connection Console that is readable by all employees to see both outbound and
inbound pending and actioned. Once people are used to our connection process, we may expand
access." Employees read it (access.CONNECTION_CONSOLE_ROLES, the login's own role, never
act-as); admin acts in it (access.CONNECTION_SEND_ROLES).

POST /wcapi/_manage/ {"action": "get_connection_console", "params": {direction, status, limit, offset}}
— a _manage action, because routes are the REST channel only (tests/test_route_shape.py). Its
role gate is manage_view._ACTION_ROLES, from access.CONNECTION_CONSOLE_ROLES.

Secrets never leave: each row is built from the named facts below and nothing else. A bundle's
payload, encryption, maps, rules and conflicts are never read here, the Connection is reduced to
its id and name, and the partner's reply contributes only its error text, cut to 300 characters.
"""
from __future__ import annotations

from typing import Any, Dict

from apps.sync.services.bundle_import import waiting


#: The partner's reply: only these keys say what went wrong.
_ERROR_KEYS = ('error', 'detail', 'message')
ERROR_CHARS = 300
MAX_LIMIT = 200


def _record(bundle) -> Dict[str, Any]:
    """What record the bundle carried: the model and the ids its config and reply name."""
    config = bundle.config if isinstance(bundle.config, dict) else {}
    response = bundle.response if isinstance(bundle.response, dict) else {}
    out: Dict[str, Any] = {'model': bundle.model_name or ''}
    for key in ('purchase_id', 'purchase_ida'):
        if config.get(key) not in (None, ''):
            out[key] = config[key]
    for key in ('order_id', 'order_ida'):
        if response.get(key) not in (None, ''):
            out[key] = response[key]
    return out


def _error(bundle) -> str:
    response = bundle.response if isinstance(bundle.response, dict) else {}
    for key in _ERROR_KEYS:
        value = response.get(key)
        if isinstance(value, str) and value:
            return value[:ERROR_CHARS]
    if response.get('http_status'):
        return f"partner answered HTTP {response['http_status']}"
    return bundle.alert or '' if bundle.status in ('error', 'warning', 'failed') else ''


def row(bundle) -> Dict[str, Any]:
    config = bundle.config if isinstance(bundle.config, dict) else {}
    response = bundle.response if isinstance(bundle.response, dict) else {}
    acted = config.get('acted_by') if isinstance(config.get('acted_by'), dict) else {}
    connection = bundle.connection
    return {
        'id': bundle.pk,
        'direction': bundle.direction,
        'partner': {'id': connection.pk, 'name': connection.name} if connection is not None else None,
        'record': _record(bundle),
        'status': bundle.status or '',
        'dt_created': bundle.dt_created,
        'dt_processed': bundle.dt_processed or None,
        'acted_by': ({'id': acted.get('id'), 'name': acted.get('name', ''), 'verb': acted.get('verb', ''),
                      'dt': acted.get('dt')} if acted else None),
        'waiting': waiting(bundle),
        'approved': bool(response.get('approved')),
        'error': _error(bundle),
        'bundle_uuid': config.get('bundle_uuid') or '',
    }


def console(params: Dict[str, Any]) -> Dict[str, Any]:
    """The console's page of rows. The role gate ran before this (manage_view._ACTION_ROLES)."""
    from apps.core.models import Contact
    from apps.core.services import access
    from apps.sync.models import Bundle, Connection
    qs = Bundle.objects.select_related('connection').order_by('-dt_created', '-pk')
    direction = params.get('direction') or ''
    if direction:
        qs = qs.filter(direction=direction)
    state = params.get('status') or ''
    if state:
        qs = qs.filter(status=state)
    limit = max(1, min(int(params.get('limit') or 50), MAX_LIMIT))
    offset = max(0, int(params.get('offset') or 0))
    total = qs.count()
    rows = [row(b) for b in qs[offset:offset + limit]]
    user_id = params.get('_acting_user_id')
    user = Contact.objects.filter(pk=user_id).first() if user_id else None
    may_act = access.own_role(user) in access.CONNECTION_SEND_ROLES
    data = {
        'results': rows, 'total': total, 'limit': limit, 'offset': offset,
        'directions': sorted(d for d in set(Bundle.objects.values_list('direction', flat=True)) if d),
        'statuses': sorted(s for s in set(Bundle.objects.values_list('status', flat=True)) if s),
        'may_send': may_act, 'may_approve': may_act,
    }
    if may_act:
        # Admin picks the Connection to send over: its id and name, nothing more.
        data['connections'] = [{'id': c.pk, 'name': c.name} for c in
                               Connection.objects.filter(is_active=True).order_by('name')]
    return data
