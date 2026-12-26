"""serial~assign: the customer places the unit with their own customer (Bill, 2026-12-01).

    serial~assign  {contact_id}  or  {email?, name_first?, name_last?}

A reseller buys a unit and places it with a person who is their customer. That person is the
unit's contact: refs.links.contact, the standard link. There is a warranty period and a shelf
life (Bill, 2026-12-01): warranty.shelf_life {days, dt_start, dt_end}, from our sale. The first
placement inside the shelf life starts the warranty that day. With no placement in time the
warranty starts when the shelf life ends (Serial.issue_on_invoice writes those dates). A later
placement, or one after the shelf life, changes no date.

The person becomes an assignee and is invited (Bill, 2026-12-01: "the assignee receives a
confirming email to create the account"): a contact with no role gets the role 'assignee' and an
emailed link to choose a password (apps/core/services/invitation.py). A contact who already has
another role keeps it and is not invited here: this command never hands out a customer's or a
vendor's login. Placing the unit with the same person again sends the link again while they
have not used one.

Who: staff who may change serials, and a portal person of the customer that holds the unit
(Bill: "Riverside in the portal"). A portal person names the contact by email and name: they
cannot browse contacts. The email finds a contact exactly, or a new contact is made. The
contact is never one of our employees and never a person with a staff role.

A portal person learns nothing about our contacts from this (review change 8). The address they
type is attached only when it is new, or is already one of their own company's people. An
address that belongs to anyone else (another company's person, one of ours) is not attached:
the placement is recorded with the name they typed and staff are asked to finish it. The answer
is the same in every case, and the unit shows the name they typed, never the one we hold.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict

ASSIGNEE = 'assignee'


def _make_assignee(contact, serial, holder, sender_id=None) -> dict:
    """Give a contact with no role the assignee role, and invite them. {'role', 'invited', 'why'}."""
    from django.db import transaction
    from apps.communications.services import login_address
    from apps.core.models import Contact
    from apps.core.services import invitation
    from common import outbound_mail
    if contact.role in ('', 'user'):
        # 'user' is a contact with no access. The role is the command's to set, as the contact it
        # makes is; the unit's process comment names the contact and the role.
        Contact.objects.filter(pk=contact.pk).update(role=ASSIGNEE)
        contact.role = ASSIGNEE
    if contact.role != ASSIGNEE:
        return {'role': contact.role, 'invited': False, 'why': 'has_another_role'}
    if invitation.has_login(contact):
        return {'role': ASSIGNEE, 'invited': False, 'why': 'has_login'}
    if not contact.email:
        return {'role': ASSIGNEE, 'invited': False, 'why': 'no_email'}
    if not login_address.is_confirmed(contact):   # an employee runs contact~invite, which confirms it
        return {'role': ASSIGNEE, 'invited': False, 'why': 'address_not_confirmed'}
    nowhere = outbound_mail.destination_now().why
    if nowhere:            # demo data and no demo address: the person placing it is told on screen
        return {'role': ASSIGNEE, 'invited': False, 'why': nowhere}
    if not invitation.within_limits(contact, sender_id):
        return {'role': ASSIGNEE, 'invited': False, 'why': 'daily_limit'}
    by = getattr(holder, 'company', '') or 'Your supplier'
    reason = f'{by} placed unit {serial.serial_ida} with you.'
    # After the commit: a placement that is refused or rolled back sends nothing.
    transaction.on_commit(lambda: invitation.invite(contact, reason=reason))
    return {'role': ASSIGNEE, 'invited': True, 'why': ''}


#: A unit a customer holds.
HELD = ('issued', 'referenced', 'warranty', 'in-service')


def _holder_id(serial):
    return serial.sale_link_id('customer')


def _typed(data: dict) -> tuple:
    return ((data.get('email') or '').strip(), (data.get('name_first') or '').strip(),
            (data.get('name_last') or '').strip())


def _new_contact(data: dict, holder):
    from apps.core.models import Contact
    from apps.core.services.door import Actor, Refused
    from apps.core.services.save import save_record
    from common.denorm_registry import link_entry
    email, first, last = _typed(data)
    if not (email or first or last):
        raise Refused(400, 'contact_required',
                      'Name the person the unit is placed with: "email", or "name_first" and "name_last".')
    body = {k: v for k, v in (('email', email), ('name_first', first), ('name_last', last)) if v}
    body['role'] = ASSIGNEE
    if holder is not None:
        body['refs'] = {'links': {'customer': [link_entry(holder, 'customer')]}}
    made = save_record(Actor.system(source='serial~assign'), body, model_key='contact')
    return Contact.objects.get(pk=made.obj_id)


def _is_ours(contact) -> bool:
    from apps.core.services import access
    return bool(contact.is_employee or contact.is_staff or contact.role in access.STAFF_ROLES)


def _contact_for(ctx, data: dict, holder):
    """Staff: (the contact, whether it was made). By id, or by the email exactly, or made new."""
    from apps.core.models import Contact
    from apps.core.services.door import Refused
    contact = None
    if data.get('contact_id'):
        contact = Contact.objects.filter(pk=data['contact_id']).first()
        if contact is None:
            raise Refused(404, 'contact_not_found', f"No contact {data['contact_id']}.")
    email = _typed(data)[0]
    if contact is None and email:
        contact = Contact.objects.filter(email__iexact=email).first()
    if contact is not None:
        if _is_ours(contact):
            raise Refused(409, 'not_a_customer_contact',
                          "The unit is placed with the customer's own customer, not with one of our people.")
        return contact, False
    return _new_contact(data, holder), True


def _portal_contact_for(data: dict, holder):
    """A portal person: (the contact to attach or None, whether it was made, the contact left for
    staff or None). Nothing here refuses by whose the address is: that would say whose it is."""
    from django.db.models import Q
    from apps.core.models import Contact
    email = _typed(data)[0]
    # Known by any address a contact has, the login or another (its Email records): a secondary
    # address made a new contact here, which was refused email_in_use with that contact's number.
    known = (Contact.objects.filter(Q(email__iexact=email) | Q(emails__email__iexact=email)).order_by('pk').first()
             if email else None)
    if known is None:
        return _new_contact(data, holder), True, None
    theirs = (holder is not None and not _is_ours(known)
              and (known.customer_id == holder.pk
                   or any(link.get('id') == holder.pk
                          for link in ((known.refs or {}).get('links') or {}).get('customer') or []
                          if isinstance(link, dict))))
    return (known, False, None) if theirs else (None, False, known)


def _ask_staff(serial, holder, data: dict, known, asked_by) -> None:
    """The placement staff must finish: the address is a contact outside the holder's people.
    Linked to the unit only, so no portal person reads it."""
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    from common.denorm_registry import link_entry
    email, first, last = _typed(data)
    name = ' '.join(x for x in (first, last) if x) or email
    save_record(Actor.system(source='serial~assign'), {
        'action': {'en': f'Finish placing unit {serial.serial_ida} with {name}'},
        'description': {'en': (
            f"{getattr(holder, 'company', '') or 'The customer'} placed unit {serial.serial_ida} with {name} "
            f'<{email}> in the portal (asked by contact {asked_by}). That address is contact {known.pk}, who is '
            f'not one of their people, so the unit was not attached to it and no invitation was sent. Attach '
            f'the right contact with serial~assign, or tell the customer why not.')},
        'status': 'open', 'kanban_column': 'Backlog', 'priority': 2,
        'refs': {'links': {'serial': [link_entry(serial, 'serial')]}},
    }, model_key='action')


def assign(ctx) -> Dict[str, Any]:
    """Place the unit with the customer's own customer; the first placement starts the warranty."""
    from apps.core.services import access
    from apps.core.services.door import Refused
    from apps.orgs.models import Customer
    from common.denorm_registry import link_entry
    serial = ctx.obj
    holder_id = _holder_id(serial)
    if access.is_portal(ctx.actor):
        # Admitted past the role gate, so the command checks whose unit it is. Not theirs reads
        # as not found: a portal person learns nothing about another customer's units.
        # Only the customer's own people: an assignee is a portal person too, and places nothing.
        user = getattr(ctx.actor, 'user', None)
        if (ctx.actor.role not in access.PORTAL_ORDER_ROLES or not holder_id
                or getattr(user, 'customer_id', None) != holder_id):
            raise Refused(404, 'not_found', 'Record not found', 'Record not found')
    if serial.status not in HELD or not holder_id:
        raise Refused(409, 'not_with_a_customer',
                      f'A unit is placed by the customer that holds it; this one is {serial.status or "not received"}.',
                      {'status': serial.status})
    holder = Customer.objects.filter(pk=holder_id).first()
    data = ctx.data or {}
    portal = access.is_portal(ctx.actor)
    waiting = None
    if portal:
        contact, made, waiting = _portal_contact_for(data, holder)
    else:
        contact, made = _contact_for(ctx, data, holder)

    refs = dict(serial.refs) if isinstance(serial.refs, dict) else {}
    links = dict(refs.get('links') or {})
    first_time = not links.get('contact')
    if contact is not None:
        links['contact'] = [link_entry(contact, 'contact')]
    else:
        # The unit has left whoever had it: they no longer read it or claim on it, though the
        # new person is not attached until staff finish. The warranty began at the first placing.
        links.pop('contact', None)
    refs['links'] = links
    serial.refs = refs
    warranty = dict(serial.warranty) if isinstance(serial.warranty, dict) else {}
    started = False
    now = datetime.now(timezone.utc)
    by = (warranty.get('shelf_life') or {}).get('dt_end') if isinstance(warranty.get('shelf_life'), dict) else None
    in_time = bool(by) and now <= datetime.fromisoformat(by)
    if first_time and warranty.get('days') and warranty.get('started_by') == 'shelf-life' and in_time:
        warranty.update(dt_start=now.isoformat(), dt_end=(now + timedelta(days=int(warranty['days']))).isoformat(),
                        started_by='assign')
        serial.warranty = warranty
        started = True
    if portal:
        # The unit shows the name its holder typed: the name we hold is ours, not theirs to read.
        email, first, last = _typed(data)
        who = ' '.join(x for x in (first, last) if x) or email
    else:
        who = contact.attention or ' '.join(x for x in (contact.name_first, contact.name_last) if x) or contact.email
    site = {**(serial.site if isinstance(serial.site, dict) else {}), 'contact': who or ''}
    if contact is not None:
        site['contact_id'] = contact.pk
    else:
        site.pop('contact_id', None)
    serial.site = site
    serial.save()
    if contact is None:
        _ask_staff(serial, holder, data, waiting, ctx.actor.user_id)
        serial.log_action(f'Placed with {who} in the portal; staff to attach the contact',
                          notes='Warranty starts.' if started else '')
        login = {'role': '', 'invited': False, 'why': 'waits_for_staff'}
    else:
        serial.log_action('Placed with ' + (who or f'contact {contact.pk}'), doc_type='contact', doc_id=contact.pk,
                          notes='Warranty starts.' if started else '')
        login = _make_assignee(contact, serial, holder, sender_id=ctx.actor.user_id if portal else None)
    return {'serial_id': serial.pk, 'contact_id': contact.pk if contact is not None else None, 'contact_made': made,
            'role': login['role'], 'invited': login['invited'], 'not_invited_because': login['why'],
            'warranty_started': started, 'warranty': serial.warranty or {},
            # The role and the invitation are written on the unit's record: this command set them.
            'process_note': (f'serial~assign: placed with {who}' + ('; warranty starts' if started else '')
                             + (f"; contact {contact.pk} role {login['role']}" if contact is not None and login['role'] else '')
                             + ('; invitation sent' if login['invited'] else '')
                             + (f'; contact {waiting.pk} is not one of their people: staff asked to finish'
                                if waiting is not None else ''))}


def register() -> None:
    from apps.core.services import access
    from apps.core.services.verbs import CONTACT_POSTS, register_command
    # Who the unit was attached to, their role and their invitation are the unit's links, which a
    # portal person does not read: their answer is the placement and the warranty, whatever the
    # address turned out to be. Staff, who read the links, get it all.
    linked = {key: 'refs.links' for key in ('contact_id', 'contact_made', 'role', 'invited', 'not_invited_because')}
    register_command('serial', 'assign', assign, admit=access.is_portal, says=('serial_id', 'warranty_started'),
                     shows=linked, posts=(*CONTACT_POSTS, 'action'))
