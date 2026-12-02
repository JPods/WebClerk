"""serial~assign: the customer places the unit with their own customer (Bill, 2026-12-01).

    serial~assign  {contact_id}  or  {email?, name_first?, name_last?}

A reseller buys a unit and places it with a person who is their customer. That person is the
unit's contact: refs.links.contact, the standard link. There is a warranty period and an
activation period (Bill, 2026-12-01). The first placement inside the activation period starts
the warranty that day. With no placement in time the warranty starts when the activation
period ends (Serial.issue_on_invoice writes those dates). A later placement, or one after the
activation period, changes no date.

Who: staff who may change serials, and a portal person of the customer that holds the unit
(Bill: "Riverside in the portal"). A portal person names the contact by email and name: they
cannot browse contacts. The email finds a contact exactly, or a new contact is made. The
contact is never one of our employees and never a person with a staff role.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict

#: A unit a customer holds.
HELD = ('issued', 'referenced', 'warranty', 'in_service')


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
        user = getattr(ctx.actor, 'user', None)
        if not holder_id or getattr(user, 'customer_id', None) != holder_id:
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
    by = warranty.get('dt_activate_by')
    in_time = bool(by) and now <= datetime.fromisoformat(by)
    if first_time and warranty.get('days') and warranty.get('started_by') == 'activation_period' and in_time:
        warranty.update(dt_start=now.isoformat(), dt_end=(now + timedelta(days=int(warranty['days']))).isoformat(),
                        started_by='assign')
        serial.warranty = warranty
        started = True
    who = contact.attention or ' '.join(x for x in (contact.name_first, contact.name_last) if x) or contact.email
    serial.site = {**(serial.site if isinstance(serial.site, dict) else {}), 'contact_id': contact.pk, 'contact': who or ''}
    serial.save()
    serial.log_action('Placed with ' + (who or f'contact {contact.pk}'), doc_type='contact', doc_id=contact.pk,
                      notes='Warranty starts.' if started else '')
    return {'serial_id': serial.pk, 'contact_id': contact.pk, 'contact_made': made,
            'warranty_started': started, 'warranty': serial.warranty or {},
            'process_note': f'serial~assign: placed with {who}' + ('; warranty starts' if started else '')}


def register() -> None:
    from apps.core.services import access
    from apps.core.services.verbs import register_command
    register_command('serial', 'assign', assign, admit=access.is_portal)
