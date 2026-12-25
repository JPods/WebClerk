"""An invitation: a contact is emailed a link to set a password (Bill, 2026-12-01).

"When the customer creates the assignee contact record, the assignee receives a confirming
email to create the account. From then on, that contact can sign in to see the status of
their serial number(s) and any associated actions."

The link carries the contact's id and a token. The token is Django's password-reset token:
it is made from the contact's password hash and last login, so it works once (setting the
password changes the hash), it dies when the person signs in (the sign-in route writes
last_login), and it expires after settings.PASSWORD_RESET_TIMEOUT.

A forgotten password uses the same link (Bill, 2026-12-01: "Please fix this"): request_reset
emails one to a contact who has a password, and the link sets a new one. Every refresh token of
theirs is revoked, so a session opened with the old password ends.

Nothing here gives access. The role is set by whoever invites (serial~assign sets 'assignee');
the invitation only lets the person at that mailbox choose a password for the contact that
already exists. A contact that has a password is never invited; they ask for a reset themselves.

A stranger who signs up (sign_up) gets the same link and nothing else: no password is taken and
nobody is signed in until the link is used, so a login belongs to whoever reads that mailbox
(Bill, 2026-12-25, Q564 and Q625: "to complete it they must sign in with email verification").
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


def _count(keys) -> bool:
    """Count one more against each (key, limit) of the UTC day; False, counting nothing, when one is reached."""
    from datetime import datetime, timezone
    from django.core.cache import cache
    day = datetime.now(timezone.utc).strftime('%Y%m%d')
    keys = [(f'{key}:{day}', limit) for key, limit in keys]
    if any((cache.get(key) or 0) >= limit for key, limit in keys):
        return False
    for key, _limit in keys:
        cache.add(key, 0, 86400)
        cache.incr(key)
    return True


def within_limits(contact, sender_id=None, kind: str = 'invite') -> bool:
    """Count this link against the day's limits; False when one is reached."""
    keys = [(f'{kind}:contact:{contact.pk}', PER_CONTACT_PER_DAY)]
    if sender_id:
        keys.append((f'invite:sender:{sender_id}', PER_SENDER_PER_DAY))
    return _count(keys)


#: Sign-up sends mail from our server to an address a stranger typed, and makes a contact and a
#: Customer org for a new one. One visitor address may ask this many times a UTC day (the public
#: inquiry allows 5 mails an hour), and one target address is asked about PER_CONTACT_PER_DAY times.
#: Both are counted from what the visitor sent, before any record is looked up.
SIGN_UP_PER_VISITOR_PER_DAY = 5
#: The text a sign-up may carry, each no longer than the contact's own field.
SIGN_UP_TEXT = ('name_first', 'name_last', 'company', 'title')
EMAIL_MAX = 254


def sign_up_text_limits() -> dict:
    from django.contrib.auth import get_user_model
    meta = get_user_model()._meta
    return {name: meta.get_field(name).max_length for name in SIGN_UP_TEXT}


def visitor_may_sign_up(visitor_address: str) -> bool:
    """Count one sign-up against the visitor's address; False when the day's are used up."""
    return _count([(f'signup:visitor:{visitor_address}', SIGN_UP_PER_VISITOR_PER_DAY)])


def address_may_be_asked(email: str) -> bool:
    """Count one sign-up against the address typed; False when the day's are used up. Keyed on
    the address itself, not on a contact, so it reads no record."""
    import hashlib
    digest = hashlib.sha256(email.strip().lower().encode()).hexdigest()
    return _count([(f'signup:address:{digest}', PER_CONTACT_PER_DAY)])


def has_login(contact) -> bool:
    """The contact has set a password."""
    return bool(contact.password) and contact.has_usable_password()


def link_for(contact) -> str:
    from django.conf import settings
    from django.contrib.auth.tokens import default_token_generator
    base = (getattr(settings, 'PORTAL_URL', '') or '').rstrip('/')
    return f'{base}{PATH}?c={contact.pk}&t={default_token_generator.make_token(contact)}'


def invite(contact, *, reason: str = '', then: str = 'see your units and any claims on them') -> dict:
    """Email the contact a link to set a password. {'sent': bool, 'why': str}; never raises.

    ``reason`` is one plain sentence the email opens with ("Riverside placed unit SN-1 with
    you."). It is our own text, never a stranger's.
    """
    from django.conf import settings
    from common import outbound_mail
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
        + f'Open this link to choose a password. Then you can sign in to {then}. '
          f'The link works once, for {days} days:\n\n'
        + f'{link_for(contact)}\n\n'
        + 'If you did not expect this, ignore this email. Nothing changes until the link is used.\n\n'
        + f'{company}\n'
    )
    try:
        outcome = outbound_mail.send(subject=f'Your account with {company}', text=body, to=[contact.email])
    except Exception as exc:  # the placement stands; the caller reports the email was not sent
        logger.error('[INVITE] could not send to contact %s: %s', contact.pk, exc)
        return {'sent': False, 'why': 'send_failed'}
    if not outcome.sent:
        return {'sent': False, 'why': outcome.why}
    logger.info('[INVITE] sent for contact %s', contact.pk)
    return {'sent': True, 'why': ''}


def invite_command(ctx) -> dict:
    """contact~invite: an employee sends a customer's or vendor's person the link to choose a
    password (Bill, 2026-12-01: "the assignee receives a confirming email to create the account";
    until 2026-12-04 only placing a unit sent one, so a customer's own person had no way in).

    Only for a contact whose role is a portal role and who has no password yet. One of our own
    people is not invited this way. {} -> {sent, why}."""
    from apps.core.services import access
    from apps.core.services.door import Refused
    contact = ctx.obj
    if contact.role not in access.PORTAL_ROLES:
        raise Refused(409, 'not_a_portal_role',
                      'An invitation is for a customer\'s or vendor\'s person. Give this contact one of '
                      f'these roles first: {", ".join(access.PORTAL_ROLES)}.',
                      {'role': contact.role, 'roles': list(access.PORTAL_ROLES)})
    if has_login(contact):
        raise Refused(409, 'has_login', 'This contact already has a password. They can use '
                      '"Forgot password?" on the sign-in page.', {'command': 'reset'})
    if not contact.email:
        raise Refused(409, 'no_email', 'This contact has no email address to send the link to.')
    sender = getattr(getattr(ctx.actor, 'user', None), 'pk', None)
    if not within_limits(contact, sender_id=sender):
        raise Refused(429, 'invite_limit', f'{PER_CONTACT_PER_DAY} links a day go to one contact, and '
                      f'{PER_SENDER_PER_DAY} a day are sent by one person. Try again tomorrow.')
    out = invite(contact, then='your account')
    return {'contact_id': contact.pk, 'email': contact.email, **out}


def register() -> None:
    from apps.core.services.verbs import register_command
    register_command('contact', 'invite', invite_command)


def request_reset(email: str) -> bool:
    """Email a link to choose a new password, to an active contact who has one. True when sent.

    The caller answers the same whatever this returns: who is a contact is not told to a
    stranger. A contact with no password is not sent one (that is an invitation, and whoever
    gives the role sends it). At most PER_CONTACT_PER_DAY a day to one contact. On demo data the
    link goes to the demo address filled in on that account, else nowhere (outbound_mail.py)."""
    from django.conf import settings
    from django.contrib.auth import get_user_model
    from common import outbound_mail
    email = (email or '').strip()
    if not email:
        return False
    contact = get_user_model().objects.filter(email__iexact=email, is_active=True).order_by('pk').first()
    if contact is None or not has_login(contact) or not within_limits(contact, kind='reset'):
        return False
    company = getattr(settings, 'COMPANY_NAME', '') or 'WebClerk'
    days = max(1, int(getattr(settings, 'PASSWORD_RESET_TIMEOUT', 259200)) // 86400)
    body = (
        'Someone asked to choose a new password for this address. Open this link to choose one. '
        f'It works once, for {days} days:\n\n'
        f'{link_for(contact)}\n\n'
        'If that was not you, ignore this email. Nothing changes until the link is used.\n\n'
        f'{company}\n'
    )
    try:
        outcome = outbound_mail.send(subject=f'A new password for {company}', text=body,
                                     to=[contact.email], account_id=contact.pk)
    except Exception as exc:
        logger.error('[RESET] could not send to contact %s: %s', contact.pk, exc)
        return False
    if not outcome.sent:
        return False
    logger.info('[RESET] link sent for contact %s', contact.pk)
    return True


class MailNotSetUp(Exception):
    """This installation cannot send a sign-up link now. ``why`` is a code, str() is for the visitor."""

    def __init__(self, why: str, message: str):
        super().__init__(message)
        self.why = why


def require_mail() -> None:
    """Raise MailNotSetUp unless a sign-up link can leave this installation: live data, and one
    active smtp Connection. Asked before anything is made, so a sign-up never half happens."""
    from apps.sync.services.connections import ConnectionUnavailable, active_connection
    from common import outbound_mail
    now = outbound_mail.mode()
    if now != outbound_mail.REAL:
        raise MailNotSetUp('not_live_data', (
            'This is not live data, so no sign-up email is sent from it and no account was made. '
            'Ask whoever runs this server for a login.') if now == outbound_mail.DEMO else (
            'This server is not sending email now, so no account was made. Ask whoever runs it.'))
    try:
        active_connection('smtp')
    except ConnectionUnavailable:
        raise MailNotSetUp('no_mail_connection', (
            'This installation cannot send email yet, so it cannot confirm your address and no '
            'account was made. Whoever runs it sets up the outbound mail Connection (smtp) first; '
            'then sign up again.'))


def sign_up(email: str, *, name_first: str = '', name_last: str = '', company: str = '',
            title: str = '') -> None:
    """A stranger asks for an account: the address is emailed the link to choose a password.

    Anyone may sign up, as on any e-commerce site, and becomes a customer of their own, with a
    Customer org made for them, never one matched by name (Bill, 2026-10-30). The contact made
    here has no password, so it is no login until the link is used. Returns nothing, and the
    caller answers the same whatever happened: an address that already has a login is sent the
    link to choose a new password (request_reset), so "a link is on its way" is true for them;
    a contact with no login whose role is not a portal role (one of our own people, or the
    default 'user' an inquiry leaves) is sent nothing, since whoever gives the role invites; and
    a customer's or vendor's person who has no password yet is sent the link again.
    Raises MailNotSetUp, before making anything, when no link can be sent."""
    from django.contrib.auth import get_user_model
    from django.db import transaction
    from apps.core.services import access
    from apps.core.services.door import Actor
    from apps.core.services.new import new_record
    from apps.core.services.save import save_record
    require_mail()
    contact = get_user_model().objects.filter(email__iexact=email).order_by('pk').first()
    if contact is None:
        actor = Actor.system('wcapi')
        name_first, name_last = name_first or 'User', name_last or 'Account'
        with transaction.atomic():
            org = new_record(actor, 'customer', {})
            save_record(actor, {'company': company or f'{name_first} {name_last}', 'email': email},
                        model_key='customer', record_id=org.obj_id)
            made = new_record(actor, 'contact', {})
            save_record(actor, {'email': email, 'name_first': name_first, 'name_last': name_last,
                                'company': company, 'title': title, 'role': 'customer',
                                'customer_id': org.obj_id},
                        model_key='contact', record_id=made.obj_id)
        contact = get_user_model().objects.get(pk=made.obj_id)
    elif not contact.is_active:
        return
    elif has_login(contact):
        # They have a login already, whatever their role: the link that is "on its way" is the one
        # to choose a new password, as "Forgot password?" sends (its own limit a day applies).
        request_reset(email)
        return
    elif contact.role not in access.PORTAL_ROLES:
        return
    invite(contact, reason='Someone asked to open an account for this address.', then='your account')


def _end_sessions(contact) -> None:
    """Revoke every outstanding refresh token: a session opened with the old password ends."""
    from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken
    for outstanding in OutstandingToken.objects.filter(user_id=contact.pk).exclude(blacklistedtoken__isnull=False):
        BlacklistedToken.objects.get_or_create(token=outstanding)


def accept(contact_id, token: str, password: str) -> Optional[object]:
    """Set the password when the token is this contact's and still good. The contact, or None.

    The token is made from the password hash, so one made for an invitation dies when the
    password is first set, and one made for a reset dies when it is used. Raises django
    ValidationError when the password is too weak."""
    from django.contrib.auth import get_user_model
    from django.contrib.auth.password_validation import validate_password
    from django.contrib.auth.tokens import default_token_generator
    try:
        contact = get_user_model().objects.filter(pk=int(contact_id), is_active=True).first()
    except (TypeError, ValueError):
        return None
    if contact is None or not default_token_generator.check_token(contact, token or ''):
        return None
    validate_password(password, user=contact)
    contact.set_password(password)
    contact.save(update_fields=['password'])
    _end_sessions(contact)
    logger.info('[INVITE] password set by contact %s', contact.pk)
    return contact
