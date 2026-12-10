"""An org's contacts are the contacts whose ForeignKey of the org's role points at it
(Contact.customer / vendor / manufacturer / rep). That is the one source (Bill, 2026-10-17):
the org's ``refs.links.contact`` is served from it, and linking a contact to an org is an
edit of the contact's own field (the CONTACTS panel writes the contact), so nothing drifts."""
from __future__ import annotations

from typing import List, Optional

from apps.core.models import Contact

#: The org a contact can belong to, by org_type: the contact's ForeignKey of the same name.
CONTACT_ROLES = ('customer', 'vendor', 'manufacturer', 'rep')


def contact_role(org) -> Optional[str]:
    role = (getattr(org, 'org_type', None) or '').lower()
    return role if role in CONTACT_ROLES else None


def contacts_of(org):
    """The contacts linked to this org, its primary contact first."""
    role = contact_role(org)
    if role is None or not getattr(org, 'pk', None):
        return Contact.objects.none()
    return Contact.objects.filter(**{f'{role}_id': org.pk}).order_by('id')


def served_contact_links(org) -> List[dict]:
    """``refs.links.contact`` as the org's GET serves it."""
    links = [{'id': c.pk, 'name': c.attention or c.email or f'Contact #{c.pk}'}
             for c in contacts_of(org).only('id', 'attention', 'email')]
    primary = getattr(org, 'contact_id', None)
    links.sort(key=lambda link: link['id'] != primary)
    return links


#: What an org copies from its primary contact (Bill, 2026-10-31: a de-normalized value is
#: never edited where it is copied, only on the record it comes from). The name and email are
#: stored on the org; the pointers lead to the contact's own email/phone/address/domain.
FOLLOWED = ('attention', 'email', 'email_id', 'phone_id', 'address_id', 'domain_id')


def contact_values(contact_id) -> dict:
    """The values an org takes from this contact, as stored now."""
    row = Contact.objects.filter(pk=contact_id).values(*FOLLOWED).first() or {}
    return {k: row.get(k) for k in FOLLOWED}


def follow_contact(contact_id) -> int:
    """The orgs whose primary contact this is take its values again. Returns how many changed."""
    from django.db.models import Q
    from apps.orgs.models import OrgBase
    values = contact_values(contact_id)
    if not values:
        return 0
    stale = Q()
    for k, v in values.items():
        stale |= ~Q(**{k: v}) if v is not None else Q(**{f'{k}__isnull': False})
    return OrgBase.objects.filter(contact_id=contact_id).filter(stale).update(**values)


def lead_orgs_without_a_primary(contact) -> int:
    """The first contact linked to an org becomes its primary contact (Bill, 2026-12-10: "with
    the first contact added to a new customer, the customer attention, email, ... should auto
    populate from the contact record"). The org then follows it (follow_contact), so what the
    user types on the contact shows on the org. An org that has a primary contact is left alone."""
    from apps.orgs.models import OrgBase
    ids = [getattr(contact, f'{role}_id', None) for role in CONTACT_ROLES]
    ids = [i for i in ids if i]
    if not ids:
        return 0
    return OrgBase.objects.filter(pk__in=ids, contact_id__isnull=True).update(contact_id=contact.pk)


# ── Bill, 2026-11-08: the org's contacts follow its name ─────────────────────────────────────────

def primary_contacts_of(org):
    """The contacts whose primary affiliation is this org — the first of customer > vendor >
    manufacturer > rep that is set (the order Contact.save takes its company from): a contact
    that belongs to another customer and to this vendor shows the customer's name, not ours."""
    role = contact_role(org)
    if role is None or not getattr(org, 'pk', None):
        return Contact.objects.none()
    earlier = {f'{r}__isnull': True for r in CONTACT_ROLES[:CONTACT_ROLES.index(role)]}
    return Contact.objects.filter(**{f'{role}_id': org.pk}, **earlier)


def rename_contacts(actor, org) -> dict:
    """Renaming an org renames its contacts (Bill, 2026-11-08: "On saving the Customer, the
    Company name in the contact should update to the Customer saved value"): every contact whose
    primary affiliation is this org, and its primary contact when that one belongs to no org by a
    role FK, take the org's company; each is versioned as an edit. A contact another person holds is left for
    them and named. Returns {renamed: [ids], held: [{id, held_by}]}."""
    from django.db.models import F, Q
    from django.utils import timezone
    from apps.core.services.edit_hold import holder
    company = (org.company or '').strip()
    if not company:
        return {'renamed': [], 'held': []}
    who = Q(pk__in=primary_contacts_of(org).values('pk'))
    if getattr(org, 'contact_id', None):
        # The primary contact only when it belongs to no org by a role FK: one linked to another
        # org shows that org's name (Contact.save), and the two rules would fight over it.
        who |= Q(pk=org.contact_id, **{f'{r}__isnull': True for r in CONTACT_ROLES})
    stale = list(Contact.objects.filter(who).exclude(company=company).values_list('pk', flat=True))
    held, renamed = [], []
    for pk in stale:
        hold = holder('contact', pk)
        if hold and hold['contact_id'] != getattr(actor, 'user_id', None):
            held.append({'id': pk, 'held_by': hold['name']})
        else:
            renamed.append(pk)
    if renamed:
        Contact.objects.filter(pk__in=renamed).update(
            company=company, version=F('version') + 1,
            dt_modified=int(timezone.now().timestamp() * 1000))
    return {'renamed': renamed, 'held': held}
