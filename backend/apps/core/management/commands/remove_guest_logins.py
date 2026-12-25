"""remove_guest_logins: delete the contacts the Cloudflare sign-in made, and only those.

That sign-in was removed on 2026-12-25 (Bill, Q625: a guest is a visitor with no login row; an
emailed link is the only way to a login). It made a contact for any address it had not seen:
role 'guest', no password, no name, no company, belonging to nobody. This command lists every
contact with the role guest and says of each whether it is still exactly that.

Without --apply nothing is deleted. With --apply a contact is deleted, through the door (which
keeps its echo), only when all of this holds:

- it has no usable password, and is not staff or superuser;
- it has no name, company or title, and no customer, vendor, manufacturer or rep;
- no record names it: no row of any model points at it by a relation, and no row holds its id in
  a field that names a contact (contact_id, ..._contact_id, user_id, assigned_to_id, ..._by).
  The one Email record that holds its own sign-in address is the contact itself and does not count.

Every other guest contact is a person someone gave a password to, or put on a customer, an order
or another record. It is listed with the reason and left for a person to decide (give it a real
role, or delete it by hand). Ids kept inside JSON (a roster, a refs list) are not searched; a
contact this command would delete has never been given a role, a name or an org, so nothing
could have put it on a roster by choosing it from a list of people.

Usage:
    python manage.py remove_guest_logins            # list only
    python manage.py remove_guest_logins --apply
"""
from django.core.management.base import BaseCommand, CommandError

#: Login bookkeeping that goes with the contact, not business records.
NOT_BUSINESS = ('token_blacklist', 'sessions', 'admin')
BLANK_TEXT = ('name_first', 'name_last', 'company', 'title')
NO_ORG = ('customer_id', 'vendor_id', 'manufacturer_id', 'rep_id')
#: A contact saved with an email keeps that address in an Email record of its own (Contact
#: ._sync_primary_communication_links); that one row is the contact itself, not a record someone attached.
OWN_EMAIL = 'communications.email'
INTEGERS = ('IntegerField', 'BigIntegerField', 'PositiveIntegerField', 'PositiveBigIntegerField')


def _names_a_contact(field_name: str) -> bool:
    return (field_name in ('contact_id', 'user_id', 'assigned_to_id')
            or field_name.endswith('_contact_id') or field_name.endswith('_by'))


def records_naming(contact) -> list:
    """'model.field (count)' for every row that points at this contact."""
    from django.apps import apps
    found = []
    for rel in type(contact)._meta.related_objects:
        model = rel.related_model
        if model._meta.app_label in NOT_BUSINESS:
            continue
        rows = model._base_manager.filter(**{rel.field.name: contact.pk})
        if model._meta.label_lower == OWN_EMAIL and contact.email:
            rows = rows.exclude(email__iexact=contact.email)
        count = rows.count()
        if count:
            found.append(f'{model._meta.label_lower}.{rel.field.name} ({count})')
    for model in apps.get_models():
        if model._meta.proxy or model._meta.app_label in NOT_BUSINESS:
            continue
        for field in model._meta.concrete_fields:
            if field.is_relation or field.get_internal_type() not in INTEGERS or not _names_a_contact(field.name):
                continue
            count = model._base_manager.filter(**{field.name: contact.pk}).count()
            if count:
                found.append(f'{model._meta.label_lower}.{field.name} ({count})')
    return found


def why_kept(contact) -> list:
    """The reasons this guest contact is not provably an automatic guest login; [] when it is."""
    from apps.core.services.invitation import has_login
    why = []
    if has_login(contact):
        why.append('has a usable password')
    if contact.is_staff or contact.is_superuser:
        why.append('is staff or superuser')
    filled = [name for name in BLANK_TEXT if (getattr(contact, name) or '').strip()]
    if filled:
        why.append('has ' + ', '.join(filled))
    orgs = [name for name in NO_ORG if getattr(contact, name)]
    if orgs:
        why.append('belongs to ' + ', '.join(orgs))
    named = records_naming(contact)
    if named:
        why.append('named on ' + ', '.join(named))
    return why


class Command(BaseCommand):
    help = "List contacts with role 'guest'; with --apply delete those that are provably the removed Cloudflare sign-in's"

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true',
                            help='delete the provably automatic ones; without it everything is only listed')

    def handle(self, *args, **opts):
        from apps.core.models import Contact
        from apps.core.services.delete import delete_record
        from apps.core.services.door import Actor, Refused
        rows = list(Contact.objects.filter(role__iexact='guest').order_by('pk'))
        if not rows:
            self.stdout.write('No contact has the role guest.')
            return
        actor = Actor.system('command')
        deleted, kept, refused = 0, 0, []
        for contact in rows:
            why = why_kept(contact)
            if why:
                kept += 1
                self.stdout.write(f'  KEPT for a person to decide: contact {contact.pk} {contact.email}: {"; ".join(why)}')
            elif not opts['apply']:
                self.stdout.write(f'  would delete contact {contact.pk} {contact.email}')
            else:
                try:
                    delete_record(actor, 'contact', contact.pk, visible_only=False)
                    deleted += 1
                    self.stdout.write(f'  deleted contact {contact.pk} {contact.email}')
                except Refused as e:
                    refused.append(contact.pk)
                    self.stdout.write(self.style.ERROR(f'  NOT deleted contact {contact.pk} {contact.email}: {e}'))
        if not opts['apply']:
            self.stdout.write(f'{len(rows)} listed ({kept} kept for a person), none deleted. Run again with --apply.')
            return
        self.stdout.write(f'{deleted} deleted, {kept} kept for a person to decide.')
        if refused:
            raise CommandError(f'{len(refused)} were refused by the door: {refused}')
