"""The person a shell command runs for: a shell has no login of its own, so the command is told one."""
from __future__ import annotations

from django.core.management.base import CommandError


def named_login(email: str):
    """The active admin or superuser whose login email this is, or the command stops."""
    from apps.core.models import Contact
    from apps.core.views.save_view import login_authority
    email = (email or '').strip()
    contact = Contact.objects.filter(email__iexact=email, is_active=True).first() if email else None
    if contact is None or not login_authority(contact):
        raise CommandError('This needs --by: the login email of an active admin or superuser here.')
    return contact
