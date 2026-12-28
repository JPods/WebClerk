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

One of our own people gets their first login the same way (Bill, 2026-12-25, Q649: "the admin
enters name, email and role; the person sets a password from the link"): an admin makes the
contact through the door, then runs contact~invite on it. Only an admin invites an employee, a
rep or another admin. Only a superuser invites a contact ticked is_superuser (Q654). An agent
login is never made by invitation.
contact~invite makes every earlier unused link of that contact dead, so the newest is the only
one; contact~uninvite withdraws it. Neither needs a field: the token is made from the password
hash, and a contact with no password is given a new unusable one, which is a new hash.

With no smtp Connection nothing is emailed and nobody is told it was. An admin is answered with
the link itself, to hand over (Q653; as manage.py add_owner --link prints one at the server);
anyone else is refused and told to ask an admin. The record's process comment says who and when.

A stranger who signs up (sign_up) gets the same link and nothing else: no password is taken and
nobody is signed in until the link is used, so a login belongs to whoever reads that mailbox
(Bill, 2026-12-25, Q564 and Q625: "to complete it they must sign in with email verification").
"""
from __future__ import annotations

import logging
from typing import Optional

from apps.core.services.access import STAFF_ROLES

logger = logging.getLogger(__name__)

PATH = '/accept'
#: A placement by a portal person sends mail from our server to an address they typed. Capped so
#: a signed-in customer cannot use it to send mail in bulk: links to one contact per UTC day, and
#: invitations one person may cause per UTC day.
PER_CONTACT_PER_DAY = 3
PER_SENDER_PER_DAY = 20
#: Our own people, who get a first login by an admin's invitation (Q649): the staff roles a
#: person holds. Not agent (a program's login). Superuser is a tick-box, not a role (_may_invite).
OWN_PEOPLE_ROLES = tuple(r for r in STAFF_ROLES if r not in ('superuser', 'agent'))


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


def is_a_login(contact) -> bool:
    """Guarded as a login (Q812): the contact has chosen a password, or is one of our own people and will.
    Only an admin invites one of those (Q649), and the invitation goes to the address on the contact. Known by
    is_employee, is_staff or the role: the role is all that a person made on the contact form has. A customer's
    or vendor's person with no password is not one yet; staff correct that address (Q659)."""
    return (has_login(contact) or bool(getattr(contact, 'is_employee', False) or getattr(contact, 'is_staff', False))
            or (getattr(contact, 'role', '') or '').strip().lower() in OWN_PEOPLE_ROLES)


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


def has_mail_connection() -> bool:
    """One active Connection with channel smtp is this database's own: a link can be emailed."""
    from apps.sync.services.connections import ConnectionUnavailable, active_connection
    try:
        active_connection('smtp')
    except ConnectionUnavailable:
        return False
    return True


def _days() -> int:
    from django.conf import settings
    return max(1, int(getattr(settings, 'PASSWORD_RESET_TIMEOUT', 259200)) // 86400)


def _may_invite(ctx) -> None:
    """Refuse unless this actor may give this contact a way to choose a password.

    A customer's or vendor's person: any employee who may change contacts (the command gate).
    One of our own people (an employee role, admin, rep): an admin only, by their own role, never
    an act-as. A contact ticked is_superuser: a superuser only. An agent login: nobody."""
    from apps.core.services import access
    from apps.core.services.door import Refused
    contact = ctx.obj
    if contact.is_superuser:
        # Q654: an owner sets up superusers as they see fit. Only a superuser gives that.
        if not ctx.actor.is_superuser_login:
            raise Refused(403, 'superuser_only', 'This contact is a superuser. Only a superuser invites one.')
        return
    if contact.role in access.PORTAL_ROLES:
        return
    if contact.role not in OWN_PEOPLE_ROLES:
        raise Refused(409, 'no_login_role',
                      'This contact has no role that signs in. Give it a role first: one of our own '
                      f'people is {", ".join(OWN_PEOPLE_ROLES)}; a customer\'s or vendor\'s person is '
                      f'{", ".join(access.PORTAL_ROLES)}.',
                      {'role': contact.role, 'roles': list(OWN_PEOPLE_ROLES + access.PORTAL_ROLES)})
    if not access.is_admin(ctx.actor):
        raise Refused(403, 'admin_only', f'Only an admin invites one of our own people ({contact.role}). '
                      'Ask an admin to run Invite on this contact.', {'role': contact.role})


def _kill_links(contact) -> None:
    """Every link made so far for a contact with no password stops working: a new unusable
    password is a new hash, and the token is made from the hash."""
    contact.set_unusable_password()
    contact.save(update_fields=['password'])


def invite_command(ctx) -> dict:
    """contact~invite: the contact is sent the link to choose a password (Bill, 2026-12-01: "the
    assignee receives a confirming email to create the account"; 2026-12-25, Q649, for our own
    people). Who may: _may_invite. Only for a contact with no password yet. An employee who runs it
    confirms the address; anyone else is refused while the address waits for that. Run again when the
    link has expired: the earlier link stops working and a new one goes out.

    {} -> {sent, why}; and for an admin when there is no smtp Connection, {link, link_note}."""
    from apps.communications.services import login_address
    from apps.core.services import access
    from apps.core.services.door import Refused
    contact = ctx.obj
    _may_invite(ctx)
    if has_login(contact):
        # The way on is the link to a new password (request_reset), which only email carries.
        mail = has_mail_connection()
        raise Refused(409, 'has_login',
                      'This contact has already used an invitation and chosen a password, so there is no '
                      'invitation to send again. ' + (
                          'If they cannot sign in, email them a link to choose a new password; "Forgot '
                          'password?" on the sign-in page sends the same link.' if mail else
                          'If they cannot sign in, they need a link to choose a new password, and this '
                          'installation cannot email one yet: set up the outbound mail Connection (smtp), '
                          'then they use "Forgot password?" on the sign-in page.'),
                      {'command': 'reset'} if mail else {})
    if not contact.is_active:
        raise Refused(409, 'inactive', 'This contact is not active, so it cannot sign in. Make it '
                      'active first.')
    if not contact.email:
        raise Refused(409, 'no_email', 'This contact has no email address to send the link to.')
    confirmed = login_address.is_confirmed(contact)
    if not confirmed and access.own_role(getattr(ctx.actor, 'user', None)) not in access.EMPLOYEE_ROLES:
        raise Refused(409, 'address_not_confirmed',
                      'This address was given by someone from outside the company, so an employee '
                      'confirms it before a link to this login goes to it. Ask one to check the address '
                      'and run Invite on this contact.')
    mail = has_mail_connection()
    if not mail and not access.is_admin(ctx.actor):
        raise Refused(503, 'no_mail_connection',
                      'This installation cannot send email yet (no active Connection with channel '
                      'smtp), so no invitation was sent. Ask an admin: an admin who runs Invite is '
                      'given the link to hand over.')
    sender = getattr(getattr(ctx.actor, 'user', None), 'pk', None)
    if not within_limits(contact, sender_id=sender):
        raise Refused(429, 'invite_limit', f'{PER_CONTACT_PER_DAY} links a day go to one contact, and '
                      f'{PER_SENDER_PER_DAY} a day are sent by one person. Try again tomorrow.')
    if not confirmed:
        login_address.confirm(contact)      # the employee who sends the link there vouches for it
    _kill_links(contact)
    answer = {'contact_id': contact.pk, 'email': contact.email}
    if not mail:
        name = ' '.join(n for n in (contact.name_first, contact.name_last) if n) or contact.email
        note = (f'NOT EMAILED: this installation has no mail Connection (smtp). This is the one-time '
                f'link for {name} ({contact.role}). Hand it to them yourself, and to nobody else: '
                f'whoever opens it chooses the password for this login. It works once, for {_days()} '
                f'days. Run Invite again for a new one, or Withdraw invitation to stop it.')
        logger.warning('[INVITE] no smtp Connection: link for contact %s (%s) handed to admin %s',
                       contact.pk, contact.role, sender)
        return {**answer, 'sent': False, 'why': 'no_mail_connection', 'link': link_for(contact),
                'link_note': note,
                'messages': ['Not emailed: there is no mail Connection. The link was shown to you to hand over'],
                'process_note': 'contact~invite: not emailed (no smtp Connection); the one-time link '
                                'was given to this admin to hand over'}
    out = invite(contact, then='your account')
    if out['why'] == 'send_failed':
        raise Refused(502, 'send_failed', 'The mail server did not take the invitation, so nothing '
                      'was sent. Check the mail Connection (smtp), then run Invite again.')
    return {**answer, **out,
            'messages': [f'The link was emailed to {contact.email}' if out['sent'] else f'Not sent ({out["why"]})'],
            'process_note': (f'contact~invite: link emailed to {contact.email}' if out['sent']
                             else f'contact~invite: not sent ({out["why"]})')}


def uninvite_command(ctx) -> dict:
    """contact~uninvite: an invitation not yet used is withdrawn; its link stops working. The same
    people may as may invite this contact. {} -> {withdrawn}."""
    from apps.core.services.door import Refused
    contact = ctx.obj
    _may_invite(ctx)
    if has_login(contact):
        raise Refused(409, 'has_login', 'There is no unused invitation to withdraw: this contact has '
                      'already chosen a password.')
    _kill_links(contact)
    logger.info('[INVITE] withdrawn for contact %s by %s', contact.pk,
                getattr(getattr(ctx.actor, 'user', None), 'pk', None))
    return {'contact_id': contact.pk, 'withdrawn': True,
            'messages': ['No link sent to this contact works now'],
            'process_note': 'contact~uninvite: any unused invitation link no longer works'}


def register() -> None:
    from apps.core.services.verbs import CONTACT_POSTS, register_command
    # `email` is the contact's own column and leaves as a read would let it. `link` and `link_note`
    # are given only to an admin, and only when nothing could be emailed (invite_command). Each
    # saves the contact (a new unusable password kills earlier links), which posts what any
    # contact save posts.
    register_command('contact', 'invite', invite_command,
                     says=('contact_id', 'sent', 'why', 'link', 'link_note', 'messages'), posts=CONTACT_POSTS[1:])
    register_command('contact', 'uninvite', uninvite_command, says=('contact_id', 'withdrawn', 'messages'),
                     posts=CONTACT_POSTS[1:])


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


def tell_old_address(contact_id, address: str) -> bool:
    """Tell the person, at the address they signed in with, that another changed it (Q812). True when sent;
    never raises, as the change stands. The new address is not named: the old mailbox may not be theirs."""
    from django.conf import settings
    from common import outbound_mail
    if not has_mail_connection():
        logger.info('[LOGIN] contact %s not told that its address was changed: no mail Connection', contact_id)
        return False
    company = getattr(settings, 'COMPANY_NAME', '') or 'WebClerk'
    try:
        outcome = outbound_mail.send(subject=f'Your sign-in address at {company} was changed', to=[address], text=(
            f'An administrator at {company} changed the address you sign in with. This address no longer signs '
            'you in, and you were signed out everywhere.\n\n'
            f'If you did not expect this, tell {company} now.\n'))
    except Exception as exc:  # the change stands
        logger.error('[LOGIN] could not tell contact %s that its address was changed: %s', contact_id, exc)
        return False
    if not outcome.sent:
        logger.info('[LOGIN] contact %s not told that its address was changed: %s', contact_id, outcome.why)
    return outcome.sent


class MailNotSetUp(Exception):
    """This installation cannot send a sign-up link now. ``why`` is a code, str() is for the visitor."""

    def __init__(self, why: str, message: str):
        super().__init__(message)
        self.why = why


def require_mail() -> None:
    """Raise MailNotSetUp unless a sign-up link can leave this installation: live data, and one
    active smtp Connection. Asked before anything is made, so a sign-up never half happens."""
    from common import outbound_mail
    now = outbound_mail.mode()
    if now != outbound_mail.REAL:
        raise MailNotSetUp('not_live_data', (
            'This is not live data, so no sign-up email is sent from it and no account was made. '
            'Ask whoever runs this server for a login.') if now == outbound_mail.DEMO else (
            'This server is not sending email now, so no account was made. Ask whoever runs it.'))
    if not has_mail_connection():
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
    a customer's or vendor's person who has no password yet is sent the link again, unless the
    address was given by someone from outside the company and no employee has confirmed it
    (communications.services.login_address, Q678): whoever reads that mailbox is then sent nothing.
    Raises MailNotSetUp, before making anything, when no link can be sent."""
    from django.contrib.auth import get_user_model
    from django.db import transaction
    from apps.communications.services import login_address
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
    elif not login_address.is_confirmed(contact):
        logger.warning('[INVITE] sign-up for contact %s sent nothing: its address was given from outside the company '
                       'and no employee has confirmed it (run Invite on the contact)', contact.pk)
        return
    invite(contact, reason='Someone asked to open an account for this address.', then='your account')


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
    contact.save(update_fields=['password'])          # and every session opened before it ends (sessions.py)
    logger.info('[INVITE] password set by contact %s', contact.pk)
    return contact
