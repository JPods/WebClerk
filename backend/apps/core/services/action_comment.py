"""action~comment: add one entry to an Action's comments.public (Bill, 2026-12-01).

    action~comment  {text}

"As events take place, they are recorded in the action record.comments.public. This is appended
to, not edited." comments.public is what the customer and the person a unit is placed with read.
It is in no portal role's edit list, so a save cannot change it; this command is the one way a
portal person writes there, and it only adds.

Who: staff who may change Actions, and a portal person on an Action they can see (their role's
scope decides that: a customer's Actions, or the Actions on units placed with an assignee).
"""
from __future__ import annotations

from typing import Any, Dict

CHANNEL = 'public'


def add_public(action, text: str, *, user=None, source: str = '') -> bool:
    """Append to comments.public and store it. For a command that records an event."""
    from apps.core.services.comment_stamp import append_comment
    from common.schemas.envelopes import COMMENT_TEXT_MAX_LEN
    if not append_comment(action, CHANNEL, str(text)[:COMMENT_TEXT_MAX_LEN], user=user, source=source or None):
        return False
    type(action).objects.filter(pk=action.pk).update(comments=action.comments)
    return True


def comment(ctx) -> Dict[str, Any]:
    """Add one entry to the Action's public comments. Entries are never edited or removed."""
    from apps.core.services import access
    from apps.core.services.door import Refused
    from common.schemas.envelopes import COMMENT_CHANNEL_MAX_COUNT, COMMENT_TEXT_MAX_LEN
    action = ctx.obj
    if access.is_portal(ctx.actor):
        # Admitted past the edit gate, so the command checks the person can see this Action.
        from apps.core.services.record_serialize import visible_queryset
        if not visible_queryset('action', actor=ctx.actor)[1].filter(pk=action.pk).exists():
            raise Refused(404, 'not_found', 'Record not found', 'Record not found')
    text = str((ctx.data or {}).get('text') or '').strip()
    if not text:
        raise Refused(400, 'text_required', 'Say what to add: "text".')
    if len(text) > COMMENT_TEXT_MAX_LEN:
        raise Refused(400, 'text_too_long', f'A comment is at most {COMMENT_TEXT_MAX_LEN} characters.',
                      {'max': COMMENT_TEXT_MAX_LEN})
    have = (action.comments or {}).get(CHANNEL) if isinstance(action.comments, dict) else None
    if len(have or []) >= COMMENT_CHANNEL_MAX_COUNT:
        raise Refused(409, 'comments_full', f'This Action has {COMMENT_CHANNEL_MAX_COUNT} public comments, the most '
                      'one holds. Ask for a new Action.', {'max': COMMENT_CHANNEL_MAX_COUNT})
    add_public(action, text, user=getattr(ctx.actor, 'user', None), source='action~comment')
    entries = action.comments[CHANNEL]
    return {'action_id': action.pk, 'count': len(entries), 'entry': entries[-1]}


def register() -> None:
    from apps.core.services import access
    from apps.core.services.verbs import Holds, register_command
    register_command('action', 'comment', comment, admit=access.is_portal, says=('action_id', 'count'),
                     holds={'entry': Holds('action', shows={
                         leaf: f'comments.{CHANNEL}.{leaf}' for leaf in ('key', 'mgs', 'source', 'time', 'user', 'user_id')})})
