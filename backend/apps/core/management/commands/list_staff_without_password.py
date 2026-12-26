"""list_staff_without_password: who of our own people cannot sign in. Reads only; changes nothing.

Run it on each installation BEFORE the release that removes the Cloudflare sign-in (2026-12-25,
Q625; deploy gate A in the review of fix/w8). That sign-in let any known contact in, staff
included, with no password. Afterwards such a person is locked out: "Forgot password?" sends
nothing to a contact with no password.

It lists each active contact that has a staff role, or the staff or superuser flag, and no usable
password: id, email, role and flags. It prints no password, hash, token or key. It then says how
many admins can sign in by password; if none can, nobody could repair the others from inside, and
the command ends with an error so a deploy script stops.

To give one of them a way in: an admin runs Invite to sign in on the contact (services/invitation.py).
When nobody can sign in, `manage.py add_owner` at the server makes a superuser who can.

Usage:
    python manage.py list_staff_without_password
"""
from django.core.management.base import BaseCommand, CommandError


def staff_without_password():
    """(locked out, admins who can sign in by password): two lists of contacts, read only."""
    from django.db.models import Q
    from apps.core.models import Contact
    from apps.core.services import access
    from apps.core.services.invitation import has_login
    staff = Contact.objects.filter(is_active=True).filter(
        Q(role__in=access.STAFF_ROLES) | Q(is_staff=True) | Q(is_superuser=True)).order_by('role', 'pk')
    locked_out = [c for c in staff if not has_login(c)]
    admins = [c for c in staff if has_login(c) and (c.is_superuser or c.role == 'admin')]
    return locked_out, admins


class Command(BaseCommand):
    help = 'List active staff logins that have no usable password (read only; prints no secret)'

    def handle(self, *args, **opts):
        locked_out, admins = staff_without_password()
        for c in locked_out:
            flags = ' '.join(name for name in ('is_staff', 'is_superuser') if getattr(c, name))
            self.stdout.write(f'  no password: contact {c.pk}  {c.email or "(no email)"}  role={c.role or "(none)"}  {flags}'.rstrip())
        self.stdout.write(f'{len(locked_out)} active staff contact(s) have no usable password.')
        self.stdout.write(f'{len(admins)} admin(s) can sign in by password.')
        if not admins:
            raise CommandError('No admin can sign in by password, so nobody can invite the rest from inside. '
                               'Make an owner who can, at this server: manage.py add_owner --email <their email> '
                               '(it asks for the password at the terminal; add --link to print a one-time '
                               'link instead). They then run "Invite to sign in" on each contact above.')
