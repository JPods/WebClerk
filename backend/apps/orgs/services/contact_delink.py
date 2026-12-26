"""contact~delink: a contact is taken off its customer, vendor, manufacturer or rep.

Bill, 2026-12-09: "To delink a contact from a customer, users should have to be in to contact
record and execute a verb that has a confirm warning." The panels carry no unlink button; this
is the one way. The link is the contact's own field (contact_linking), so the command clears it.
"""
from __future__ import annotations

from typing import Any, Dict

from apps.orgs.services.contact_linking import CONTACT_ROLES


def delink(ctx) -> Dict[str, Any]:
    """{model: customer | vendor | manufacturer | rep} -> {contact_id, model, id, company}.

    Refused when the contact is not linked to one, and when it is that org's primary contact:
    the org takes its name, email, phone and address from that contact, so another is chosen
    on the org first."""
    from apps.core.services.door import Refused
    from apps.orgs.models import OrgBase
    contact = ctx.obj
    role = str((ctx.data or {}).get('model') or '').lower()
    if role not in CONTACT_ROLES:
        raise Refused(400, 'delink_model', 'Name what the contact is taken off: "model" is one of '
                      f'{", ".join(CONTACT_ROLES)}.', {'models': list(CONTACT_ROLES)})
    org_id = getattr(contact, f'{role}_id', None)
    if not org_id:
        raise Refused(409, 'not_linked', f'This contact is not linked to a {role}.', {'model': role})
    org = OrgBase.objects.filter(pk=org_id).only('id', 'company', 'contact_id').first()
    company = (getattr(org, 'company', '') or '') if org is not None else ''
    if org is not None and org.contact_id == contact.pk:
        raise Refused(409, 'primary_contact',
                      f'This contact is the primary contact of {company or role}. Choose another '
                      f'primary contact on the {role} first, then delink this one.',
                      {'model': role, 'id': org_id})
    setattr(contact, f'{role}_id', None)
    if company and (contact.company or '') == company:
        contact.company = ''
    contact.save()
    return {'contact_id': contact.pk, 'model': role, 'id': org_id, 'company': company}


def register() -> None:
    from apps.core.services.verbs import CONTACT_POSTS, register_command
    # The organization left is one of the contact's links: its id and name go to a caller who reads them.
    register_command('contact', 'delink', delink, says=('contact_id', 'model'),
                     shows={'id': 'refs.links', 'company': 'refs.links'}, posts=CONTACT_POSTS[1:])
