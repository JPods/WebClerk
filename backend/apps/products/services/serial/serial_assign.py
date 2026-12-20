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
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict

ASSIGNEE = 'assignee'


def _make_assignee(contact, serial, holder, sender_id=None) -> dict:
    """Give a contact with no role the assignee role, and invite them. {'role', 'invited', 'why'}."""
    from django.db import transaction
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


def _contact_for(ctx, data: dict, holder):
    from apps.core.models import Contact
    from apps.core.services import access
    from apps.core.services.door import Actor, Refused
    from apps.core.services.save import save_record
    from common.denorm_registry import link_entry
    contact = None
    if data.get('contact_id') and not access.is_portal(ctx.actor):
        contact = Contact.objects.filter(pk=data['contact_id']).first()
        if contact is None:
            raise Refused(404, 'contact_not_found', f"No contact {data['contact_id']}.")
    email = (data.get('email') or '').strip()
    if contact is None and email:
        contact = Contact.objects.filter(email__iexact=email).first()
    if contact is not None:
        if contact.is_employee or contact.is_staff or contact.role in access.STAFF_ROLES:
            raise Refused(409, 'not_a_customer_contact',
                          "The unit is placed with the customer's own customer, not with one of our people.")
        return contact, False
    first, last = (data.get('name_first') or '').strip(), (data.get('name_last') or '').strip()
    if not (email or first or last):
        raise Refused(400, 'contact_required',
                      'Name the person the unit is placed with: "email", or "name_first" and "name_last".')
    body = {k: v for k, v in (('email', email), ('name_first', first), ('name_last', last)) if v}
    body['role'] = ASSIGNEE
    if holder is not None:
        body['refs'] = {'links': {'customer': [link_entry(holder, 'customer')]}}
    made = save_record(Actor.system(source='serial~assign'), body, model_key='contact')
    return Contact.objects.get(pk=made.obj_id), True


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
    contact, made = _contact_for(ctx, ctx.data or {}, holder)

    refs = dict(serial.refs) if isinstance(serial.refs, dict) else {}
    links = dict(refs.get('links') or {})
    first_time = not links.get('contact')
    links['contact'] = [link_entry(contact, 'contact')]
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
    who = contact.attention or ' '.join(x for x in (contact.name_first, contact.name_last) if x) or contact.email
    serial.site = {**(serial.site if isinstance(serial.site, dict) else {}), 'contact_id': contact.pk, 'contact': who or ''}
    serial.save()
    serial.log_action('Placed with ' + (who or f'contact {contact.pk}'), doc_type='contact', doc_id=contact.pk,
                      notes='Warranty starts.' if started else '')
    login = _make_assignee(contact, serial, holder,
                           sender_id=ctx.actor.user_id if access.is_portal(ctx.actor) else None)
    return {'serial_id': serial.pk, 'contact_id': contact.pk, 'contact_made': made,
            'role': login['role'], 'invited': login['invited'], 'not_invited_because': login['why'],
            'warranty_started': started, 'warranty': serial.warranty or {},
            # The role and the invitation are written on the unit's record: this command set them.
            'process_note': (f'serial~assign: placed with {who}' + ('; warranty starts' if started else '')
                             + (f"; contact {contact.pk} role {login['role']}" if login['role'] else '')
                             + ('; invitation sent' if login['invited'] else ''))}


def register() -> None:
    from apps.core.services import access
    from apps.core.services.verbs import register_command
    register_command('serial', 'assign', assign, admit=access.is_portal)
