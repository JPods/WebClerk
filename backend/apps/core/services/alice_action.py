"""Alice's one open Action about one thing, to the system administrator.

Her daily looks (records flagged delete, documents waiting, expired Connections, unresolved bundles,
reps outside the reports, the security check, who the administrator is) each found their Action and
wrote it with a model save, past the door (L7b-005, L7c-023, L9-011). They write it here: through
save_record, by the system with source ``alice`` as the server's other notices are (verbs.
open_admin_action), so the Action's own hooks run, and a form a person holds open does not stop a notice.
"""
from __future__ import annotations

from typing import Optional


def latest(purpose: str):
    from apps.core.models import Action
    return Action.objects.filter(purpose=purpose).order_by('-id').first()


def is_open(action) -> bool:
    from apps.core.services.access import PORTAL_CLOSED_ACTION_STATUSES
    return action.status not in PORTAL_CLOSED_ACTION_STATUSES


def open_one(purpose: str):
    """The newest Action of this purpose that is still open, or None."""
    from apps.core.models import Action
    from apps.core.services.access import PORTAL_CLOSED_ACTION_STATUSES
    return (Action.objects.filter(purpose=purpose).exclude(status__in=PORTAL_CLOSED_ACTION_STATUSES)
            .order_by('-id').first())


def _save(data: dict):
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    return save_record(Actor.system(source='alice'), data, model_key='action').obj


def tell(purpose: str, label: str, *, to: int, title: str, body: str, facts: dict, priority: int = 3,
         action=None, keep_priority: bool = True):
    """Write ``action`` anew, or a new one to contact ``to`` when it is None. Returns it.

    ``facts`` is refs.alice whole: a count that is gone since yesterday is not left behind.
    ``keep_priority``: the priority a person gave an Action that is already open stands.
    """
    from apps.core.services import select_lists
    if select_lists.unlisted('action', {'purpose': purpose}):
        select_lists.add_value('action', 'purpose', purpose, label=label)
    written = {'action': {'en': title}, 'description': {'en': body}, 'refs.alice': facts}
    if action is None:
        return _save({**written, 'purpose': purpose, 'status': 'open', 'priority': priority,
                      'assigned_to': [{'id': to}]})
    if not keep_priority:
        written['priority'] = priority
    return _save({**written, 'id': action.pk})


def close(action, facts: Optional[dict] = None) -> None:
    """Complete it: nothing is left to tell. ``facts`` replaces refs.alice when given."""
    from apps.core.services.action_complete import completion
    _save({**completion(), 'id': action.pk, **({'refs.alice': facts} if facts is not None else {})})
