"""Records flagged 'delete', for an admin to clean up (Bill, 2026-11-28: "Alice can alert admin users
if there are records marked 'delete' for them to clean up").

Since core 0080 anyone may flag a record by setting its status to 'delete'; only admin and superuser
delete. Alice, daily, counts the flagged records of every model and keeps ONE open Action to the
system administrator naming the counts per model — not one per record. The next day updates that
Action's counts instead of opening another; when nothing is flagged it is closed. The pattern is
bundle_import.escalate's: system_admin.current() names who, the purpose joins the action list.
"""
from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger(__name__)

FLAG = 'delete'
PURPOSE = 'flagged_delete'


def counts() -> dict:
    """{model_name: records whose status is 'delete'}, models with none left out."""
    from apps.core.services.links_sync import concrete_models_with
    out = {}
    for model in concrete_models_with('status'):
        n = model.objects.filter(status=FLAG).count()
        if n:
            out[model._meta.model_name] = n
    return dict(sorted(out.items()))


def _open_action():
    from apps.core.models import Action
    from apps.core.services.access import PORTAL_CLOSED_ACTION_STATUSES
    return (Action.objects.filter(purpose=PURPOSE).exclude(status__in=PORTAL_CLOSED_ACTION_STATUSES)
            .order_by('-id').first())


def _text(found: dict) -> tuple[str, str]:
    total = sum(found.values())
    lines = '\n'.join(f'- {model}: {n}' for model, n in found.items())
    return (f'Clean up {total} record(s) flagged delete',
            f"{total} record(s) have status 'delete', set by someone asking for them to go. Only an "
            f"admin or superuser deletes. Open each model's list, filter status = delete, and delete "
            f"or restore them.\n\n{lines}")


def tell_admin() -> Optional[int]:
    """Alice's daily look: the one open Action made, updated or closed. Returns its id, or None."""
    from apps.core.models import Action
    from apps.core.services import select_lists, system_admin
    found = counts()
    action = _open_action()
    if not found:
        if action is not None:
            action.status = 'complete'
            action.save()
        return None
    admin = system_admin.current()
    if admin is None:
        logger.warning('flagged_delete: %d record(s) flagged and no system administrator', sum(found.values()))
        return None
    if select_lists.unlisted('action', {'purpose': PURPOSE}):
        select_lists.add_value('action', 'purpose', PURPOSE, label='Records flagged delete')
    title, body = _text(found)
    if action is None:
        action = Action(purpose=PURPOSE, status='planned', priority=3, assigned_to=[{'id': admin['id']}],
                        refs={'alice': {'source': PURPOSE}})
    action.action = {'en': title}
    action.description = {'en': body}
    action.refs = {**(action.refs or {}), 'alice': {'source': PURPOSE, 'counts': found}}
    action.save()
    return action.pk
