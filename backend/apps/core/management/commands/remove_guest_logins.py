"""remove_guest_logins: delete the contacts the Cloudflare sign-in made (role 'guest').

That sign-in was removed on 2026-12-25 (Bill, Q625: a guest is a visitor with no login row; an
emailed link is the only way to a login). The rows it left cannot sign in. This command lists
them, and with --apply deletes each through the door, which keeps its echo. One the door
refuses (it is named on other records) is reported and left for a person to decide.

Usage:
    python manage.py remove_guest_logins            # list only
    python manage.py remove_guest_logins --apply
"""
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Delete contacts with role 'guest', left by the removed Cloudflare sign-in"

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='delete them; without it they are only listed')

    def handle(self, *args, **opts):
        from apps.core.models import Contact
        from apps.core.services.delete import delete_record
        from apps.core.services.door import Actor, Refused
        rows = list(Contact.objects.filter(role__iexact='guest').order_by('pk').values_list('pk', 'email'))
        if not rows:
            self.stdout.write('No contact has the role guest.')
            return
        actor = Actor.system('command')
        refused = []
        for pk, email in rows:
            if not opts['apply']:
                self.stdout.write(f'  would delete contact {pk} {email}')
                continue
            try:
                delete_record(actor, 'contact', pk, visible_only=False)
                self.stdout.write(f'  deleted contact {pk} {email}')
            except Refused as e:
                refused.append(pk)
                self.stdout.write(self.style.ERROR(f'  NOT deleted contact {pk} {email}: {e}'))
        if not opts['apply']:
            self.stdout.write(f'{len(rows)} listed, none deleted. Run again with --apply.')
        elif refused:
            raise CommandError(f'{len(refused)} of {len(rows)} were not deleted: {refused}')
        else:
            self.stdout.write(f'{len(rows)} deleted.')
