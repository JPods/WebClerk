"""Who gave a contact its address, and whether that address may lead to the contact's login.

A rep may fill in a missing address for a person at their own customer (Bill, 2026-12-26, Q678:
"yes they may"). Whoever reads the mailbox at that address could then sign up with it and be sent the link to choose
that person's password. So an address given to a standing contact by anyone but one of our own
employees is marked where it is given, and until an employee confirms it no sign-up and no
invitation leads from it to the contact's login.

The mark is in the Email record's own history, beside created and modified:

    metadata.history.address = {dt (UTC epoch ms), contact_id, role, confirmed,
                                confirmed_by, dt_confirmed}

and a line in the record's comments.process says the same to a person. The server writes both as
the record is saved (communications.signals); a payload's own value for the mark is put back to
what is stored. No mark: an employee, our own code or an older install gave the address, and it
is taken as before.

An employee confirms an address by any of: running Invite on the contact (contact~invite), ticking
is_verified on the Email record, or typing another address there. Nothing else does: a marked record
that changes hands with its address as it was (a merge, a relink) keeps its mark, whoever moves it.

An address that arrives with a contact as it is made (serial~assign makes the person a unit is
placed with) is not marked: there was no contact before it whose login it could reach. A Connection
is the exception: every address its save sets on a contact is marked (``hold``), the contact new or
already here, at a customer or not yet (Q708; read of fix/w15, M1). Whoever sent the address would
otherwise sign up with it, now or once staff link the contact and give it a portal role.
"""
from __future__ import annotations

from datetime import datetime, timezone

LEAF = 'address'        # metadata.history.address


def _mark(metadata) -> dict:
    history = metadata.get('history') if isinstance(metadata, dict) else None
    mark = history.get(LEAF) if isinstance(history, dict) else None
    return mark if isinstance(mark, dict) else {}


def by_our_own(actor) -> bool:
    """One of our own employees, by their own role (never an act-as), or our own code."""
    from apps.core.services.access import EMPLOYEE_ROLES, own_role
    if actor is None or not actor.is_guarded:
        return True
    return not actor.acting_as and own_role(actor.user) in EMPLOYEE_ROLES


def is_confirmed(contact) -> bool:
    """False when the address this contact would sign in with was given by someone from outside
    the company and no employee has confirmed it. The one reader."""
    from apps.communications.models import Email
    metadata = Email.objects.filter(pk=contact.email_id).values_list('metadata', flat=True).first()
    return _mark(metadata).get('confirmed') is not False


def confirm(contact) -> None:
    """The acting employee confirms the address (contact~invite)."""
    from apps.communications.models import Email
    if is_confirmed(contact):
        return
    record = Email.objects.get(pk=contact.email_id)
    record.is_verified = True
    record.save()


def _given_from_outside(record, actor, now) -> tuple:
    """(the mark, the comment) for an address given by someone who is not our own employee."""
    mark = {'dt': now, 'contact_id': getattr(actor.user, 'pk', None), 'role': actor.role or '', 'confirmed': False}
    return mark, (f'Address {record.email} given by someone from outside the company (role {actor.role or "none"}). '
                  f'It does not lead to this contact\'s login until an employee confirms it: run Invite '
                  f'on the contact, or tick is_verified here.')


def hold(contact, actor) -> None:
    """Mark the address a Connection's save has just set on a contact (save.save_record, the one
    caller). Written past the signal: the login whose verb runs is the person importing, who did not
    give the address."""
    from apps.communications.models import Email
    from apps.core.services.comment_stamp import append_comment
    pointer = type(contact).objects.filter(pk=contact.pk).values_list('email_id', flat=True).first()
    record = Email.objects.filter(pk=pointer).first()
    if record is None:
        return
    mark, said = _given_from_outside(record, actor, int(datetime.now(timezone.utc).timestamp() * 1000))
    record.metadata.setdefault('history', {})[LEAF] = mark
    append_comment(record, 'process', said, user=None, source='login_address')
    Email.objects.filter(pk=record.pk).update(metadata=record.metadata, comments=record.comments, is_verified=False)


def settle(record, stored, *, made_with_contact: bool) -> bool:
    """Set the mark on an Email about to be saved. ``stored`` is its row as it stands (None when
    new). True when the mark or its comment changed. Raises Refused when someone from outside
    ticks is_verified on an address only an employee confirms."""
    from apps.core.services.comment_stamp import append_comment
    from apps.core.services.door import Refused, acting_actor
    actor = acting_actor()
    ours = by_our_own(actor)
    user = getattr(actor, 'user', None)
    now = int(datetime.now(timezone.utc).timestamp() * 1000)
    before = _mark(stored['metadata']) if stored else {}
    readdressed = stored is None or (stored['email'] or '').strip().lower() != (record.email or '').strip().lower()
    rehomed = stored is None or stored['contact_id'] != record.contact_id
    mark, said = before, ''
    if before.get('confirmed') is False and not readdressed:
        if ours and record.is_verified and not stored['is_verified']:
            mark = {**before, 'confirmed': True, 'confirmed_by': getattr(user, 'pk', None), 'dt_confirmed': now}
            said = f'Address {record.email} confirmed'
        elif rehomed and record.contact_id:
            said = (f'Address {record.email} is now at contact {record.contact_id} and still waits for an employee '
                    f'to confirm it: run Invite on the contact, or tick is_verified here.')
    elif record.contact_id and record.email and (readdressed or rehomed):
        mark = {}
        if not ours and not made_with_contact and getattr(user, 'pk', None) != record.contact_id:
            mark, said = _given_from_outside(record, actor, now)
    if mark.get('confirmed') is False and record.is_verified:
        raise Refused(403, 'address_not_confirmed',
                      'An employee confirms this address, because it was given by someone from outside the company. '
                      'Leave is_verified unticked and ask one.', {'field': 'is_verified'})
    history = record.metadata.setdefault('history', {})
    if mark:
        history[LEAF] = mark
    else:
        history.pop(LEAF, None)
    if said:
        append_comment(record, 'process', said, user=user, source='login_address')
    return mark != before or bool(said)
