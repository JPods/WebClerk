"""An invitation: a contact is emailed a link to set a password (Bill, 2026-12-01).

"When the customer creates the assignee contact record, the assignee receives a confirming
email to create the account. From then on, that contact can sign in to see the status of
their serial number(s) and any associated actions."

The link carries the contact's id and a token. The token is Django's password-reset token:
it is made from the contact's password hash and last login, so it works once (setting the
password changes the hash), and it expires after settings.PASSWORD_RESET_TIMEOUT.

Nothing here gives access. The role is set by whoever invites (serial~assign sets 'assignee');
the invitation only lets the person at that mailbox choose a password for the contact that
already exists. A contact that has a password is never invited: an invitation is not a
password reset.
"""
from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger(__name__)

PATH = '/accept'
#: A placement by a portal person sends mail from our server to an address they typed. Capped so
#: a signed-in customer cannot use it to send mail in bulk: links to one contact per UTC day, and
#: invitations one person may cause per UTC day.
PER_CONTACT_PER_DAY = 3
PER_SENDER_PER_DAY = 20


def within_limits(contact, sender_id=None) -> bool:
    """Count this invitation against the day's limits; False when one is reached."""
    from datetime import datetime, timezone
    from django.core.cache import cache
    day = datetime.now(timezone.utc).strftime('%Y%m%d')
    keys = [(f'invite:contact:{contact.pk}:{day}', PER_CONTACT_PER_DAY)]
    if sender_id:
        keys.append((f'invite:sender:{sender_id}:{day}', PER_SENDER_PER_DAY))
    if any((cache.get(key) or 0) >= limit for key, limit in keys):
        return False
    for key, _limit in keys:
        cache.add(key, 0, 86400)
        cache.incr(key)
    return True


def has_login(contact) -> bool:
    """The contact has set a password."""
    return bool(contact.password) and contact.has_usable_password()


def link_for(contact) -> str:
    from django.conf import settings
    from django.contrib.auth.tokens import default_token_generator
    base = (getattr(settings, 'PORTAL_URL', '') or '').rstrip('/')
    return f'{base}{PATH}?c={contact.pk}&t={default_token_generator.make_token(contact)}'


def invite(contact, *, reason: str = '') -> dict:
    """Email the contact a link to set a password. {'sent': bool, 'why': str}; never raises.

    ``reason`` is one plain sentence the email opens with ("Riverside placed unit SN-1 with
    you."). It is our own text, never a stranger's.
    """
    from django.conf import settings
    from django.core.mail import EmailMultiAlternatives
    if not contact.email:
        return {'sent': False, 'why': 'no_email'}
    if not contact.is_active:
        return {'sent': False, 'why': 'inactive'}
    if has_login(contact):
        return {'sent': False, 'why': 'has_login'}
    company = getattr(settings, 'COMPANY_NAME', '') or 'WebClerk'
    days = max(1, int(getattr(settings, 'PASSWORD_RESET_TIMEOUT', 259200)) // 86400)
    body = (
        (f'{reason}\n\n' if reason else '')
        + 'Open this link to choose a password. Then you can sign in to see your units and any '
          f'claims on them. The link works once, for {days} days:\n\n'
        + f'{link_for(contact)}\n\n'
        + 'If you did not expect this, ignore this email. Nothing changes until the link is used.\n\n'
        + f'{company}\n'
    )
    try:
        EmailMultiAlternatives(f'Your account with {company}', body, settings.DEFAULT_FROM_EMAIL,
                               [contact.email]).send()
    except Exception as exc:  # the placement stands; the caller reports the email was not sent
        logger.error('[INVITE] could not send to contact %s: %s', contact.pk, exc)
        return {'sent': False, 'why': 'send_failed'}
    logger.info('[INVITE] sent to contact %s', contact.pk)
    return {'sent': True, 'why': ''}


def accept(contact_id, token: str, password: str) -> Optional[object]:
    """Set the password when the token is this contact's and still good. The contact, or None.

    Raises django ValidationError when the password is too weak."""
    from django.contrib.auth import get_user_model
    from django.contrib.auth.password_validation import validate_password
    from django.contrib.auth.tokens import default_token_generator
    try:
        contact = get_user_model().objects.filter(pk=int(contact_id), is_active=True).first()
    except (TypeError, ValueError):
        return None
    if contact is None or has_login(contact) or not default_token_generator.check_token(contact, token or ''):
        return None
    validate_password(password, user=contact)
    contact.set_password(password)
    contact.save(update_fields=['password'])
    logger.info('[INVITE] accepted by contact %s', contact.pk)
    return contact
