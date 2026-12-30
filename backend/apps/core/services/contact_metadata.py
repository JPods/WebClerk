"""One way to change what a person's own contact keeps in ``metadata`` beside the record: their unsent emails
(transactions/services/unsent_emails.py) and what Alice has watched them do (ai_assistant/services/user_patterns.py).

Each of these is one key of the same JSON object, written by a different request. A writer that read the whole
object, changed its key and wrote the whole object back put the other keys back as it had read them: a search logged
while an email was failing took the failed email off the person's unsent list (browser pass m21, defect 21). So every
writer goes through ``change``: the row is locked, read, changed and written inside one transaction, and a second
writer waits for the first.

Written without a save: it is not a change to the contact as a person edits it, and must not make their open form out
of date.
"""
from __future__ import annotations

from typing import Any, Callable

from django.db import transaction

#: What ``work`` returns to say it changed nothing, so nothing is written.
UNCHANGED = object()


def change(contact_id: int, work: Callable[[dict], Any], **also) -> Any:
    """``work(metadata)`` on this contact's metadata, under the row's lock; its answer is returned. ``also`` are other
    columns written with it (dt_modified). Contact.DoesNotExist when there is no such contact."""
    from apps.core.models import Contact
    with transaction.atomic():
        metadata = Contact.objects.select_for_update().values_list('metadata', flat=True).get(pk=contact_id) or {}
        out = work(metadata)
        if out is not UNCHANGED:
            Contact.objects.filter(pk=contact_id).update(metadata=metadata, **also)
    return out
