"""Ending a login's sessions: the one way, for every reason.

A session is a refresh token (24 hours, renewed while in use) and the access tokens made with it (30
minutes each). Ending the sessions of a login puts every refresh token it holds on the blacklist, and an
access token made before that is refused from then on (auth.RoleValidatingJWTAuthentication asks
``ended_since``). Before this an access token lived out its half hour whatever had happened to its login.

Who ends them:
  - logout: every device of the person (audit M11)
  - Contact.save: the sign-in address or the password was changed by anyone but the person
    (``changed_by_another``), an emailed reset link and a command at the server included
  - sync_agent_logins: an agent login it marked or repaired. A session opened as Athena by whoever had
    captured the login outlived the repair and still cleared held files (review of fix/gates, must-fix 2)
"""
from __future__ import annotations

import datetime
import logging

logger = logging.getLogger(__name__)


def end_sessions(contact_id, why: str) -> int:
    """End every session of this login. Returns how many refresh tokens were still good."""
    from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken
    held = list(OutstandingToken.objects.filter(user_id=contact_id, blacklistedtoken__isnull=True))
    if held:
        BlacklistedToken.objects.bulk_create([BlacklistedToken(token=t) for t in held], ignore_conflicts=True)
        logger.info('[SESSIONS] %s ended for contact %s: %s', len(held), contact_id, why)
    return len(held)


def ended_since(contact_id, issued_at) -> bool:
    """This login's sessions were ended after an access token of this age was made. ``issued_at`` is the
    token's iat, in whole seconds: one made in the very second of the ending counts as made after it, so
    a person who signs out and in again at once is not refused."""
    from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken
    made = datetime.datetime.fromtimestamp(int(issued_at) + 1, tz=datetime.timezone.utc)
    return BlacklistedToken.objects.filter(token__user_id=contact_id, blacklisted_at__gte=made).exists()


def changed_by_another(contact, update_fields=None):
    """(what of the sign-in this save changes on a stored login, the address it had), when it is not the
    person's own save; None for nothing. What is 'address', 'password' or both. Asked before the save."""
    if contact._state.adding or (update_fields is not None and not {'email', 'password'} & set(update_fields)):
        return None
    from apps.core.services.door import acting_actor
    actor = acting_actor()
    if actor is not None and actor.user_id is not None and actor.user_id == contact.pk:
        return None
    was = type(contact).objects.filter(pk=contact.pk).values_list('email', 'password').first()
    if was is None:
        return None
    names = {'email', 'password'} if update_fields is None else set(update_fields)
    changed = []
    if 'email' in names and (was[0] or '').strip().lower() != (contact.email or '').strip().lower():
        changed.append('address')
    if 'password' in names and was[1] != contact.password:
        changed.append('password')
    return (' and '.join(changed), was[0] or '') if changed else None


def login_was_changed(contact, what: str, old_address: str) -> None:
    """After that save: the login's sessions end, and when an admin moved the address the person is told at
    the old one (Q812). Told after the commit, and only by the mail Connection when there is one."""
    from django.db import transaction
    from apps.core.services.door import acting_actor
    from apps.core.services.invitation import has_login, tell_old_address
    end_sessions(contact.pk, f'{what} changed by another')
    actor = acting_actor()
    if 'address' in what and old_address and has_login(contact) and actor is not None and actor.is_guarded:
        transaction.on_commit(lambda: tell_old_address(contact.pk, old_address))
