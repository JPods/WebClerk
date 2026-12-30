"""Publish an item (Bill, 2026-12-30, Q892: "yes"; one small file).

A new item starts unpublished, at security_level 0: production and an admin see it, "so they can be properly
organized before being released to general view" (Bill, 2026-12-30). The item form shows security_level read
only, so this command is the screen's way to release one:

    POST /wcapi/item/<id>/publish/   {}

It raises the item to levels.PUBLISHED_LEVEL. Who may: access.PUBLISH_ROLES, held by the door before the item is
read (verbs._may_run). An item that is published already is said so, and nothing is written.

To take the command away: this file, its line in products/apps.py, 'publish' in verbs.VERBS, the two Publish
entries on the screen (WorkflowSelect ACTION_CONFIGS.item, DataBrowser's Apply to Selection) and
tests/test_an_item_is_published.py.
"""
from __future__ import annotations

import time
from typing import Any, Dict

from django.db.models import F

from common.levels import PUBLISHED_LEVEL, UNPUBLISHED_LEVEL


def publish(ctx) -> Dict[str, Any]:
    """Publish an item a person made, so everyone whose role reads items sees it. Changes nothing else on the item."""
    item = ctx.obj
    label = item.ida or f'#{item.pk}'
    if item.security_level != UNPUBLISHED_LEVEL:
        return {'id': item.pk, 'published': False, 'already_published': True,
                'messages': [f'Item {label} is already published; nothing was changed.']}
    # The level and nothing else: the item's own save rebuilds what hangs off an item, and none of that moves here.
    type(item).objects.filter(pk=item.pk, security_level=UNPUBLISHED_LEVEL).update(
        security_level=PUBLISHED_LEVEL, version=F('version') + 1, dt_modified=int(time.time() * 1000))
    return {'id': item.pk, 'published': True, 'already_published': False,
            'messages': [f'Item {label} is published: everyone whose role reads items now sees it.'],
            'process_note': f'item~publish: security_level {UNPUBLISHED_LEVEL} to {PUBLISHED_LEVEL}'}


def register() -> None:
    from apps.core.services import access
    from apps.core.services.verbs import register_command
    register_command('item', 'publish', publish, roles=access.PUBLISH_ROLES,
                     says=('published', 'already_published', 'messages'))
