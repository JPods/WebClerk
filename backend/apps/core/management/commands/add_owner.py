"""add_owner — make the owner of this installation: a superuser, at the shell.

Bill, 2026-12-25, Q654: "Users need to control their systems as they see fit and setup superusers
as they see fit". The installer runs this at its end, before it makes the agent logins; an owner
runs it again whenever they want another superuser or have lost every way in. `manage.py createsuperuser` is this command.

    python manage.py add_owner                       # asks name and email, then the password twice
    python manage.py add_owner --email pat@example.com --first Pat --last Lee
    python manage.py add_owner --email pat@example.com --first Pat --last Lee --link

- The password is typed at the terminal, twice, and is not echoed, printed, logged or written
  anywhere but its hash on the contact. So this runs only at a terminal. `--link` prints the
  one-time link an invitation carries instead (services/invitation.link_for), once, and types no
  password; it is how a script, or an installer with no terminal, makes the owner.
- No mail is needed and none is sent.
- On a database with no person in it yet, it first asks: a new company, or the demo data? The
  answer must be what install.sh wrote in .env (DATA_SET_KIND); demo loads load_demo_data and
  marks the data demo on the company profile (mark_data_set), in one transaction, the mark first.
  `--data company|demo` answers it.
- The owner's contact and its email are at level 4 (common.levels.EMPLOYEE_LEVEL, Q752): employees and
  agents read them; reps, vendors and customers do not. One below it is raised when this runs again.
- A contact who exists is made a superuser. One who has a password keeps it unless asked
  otherwise: at a terminal the command asks whether to choose a new one (default no), and
  `--link` prints the one-time link to choose a new one. That is the way back in for an owner
  who forgot the password where no mail is set up. The old password works until the link is
  used, and stops working when it is.
- A contact whose sign-in address was removed is found by its Email record: the address is its
  login again, and a new password is chosen.
- A superuser can also tick is_superuser on another contact from inside WebClerk; this command
  is for when nobody can.

No route calls this, and a test holds that nothing in the program does.
"""
import getpass
import sys

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

KINDS = ('company', 'demo')


class Command(BaseCommand):
    help = "Make the owner: a superuser with a password typed here, or (--link) a one-time link"

    def add_arguments(self, parser):
        parser.add_argument('--email')
        parser.add_argument('--first', help='First name')
        parser.add_argument('--last', help='Last name')
        parser.add_argument('--link', action='store_true',
                            help='Print a one-time link to choose the password, instead of typing one')
        parser.add_argument('--data', choices=KINDS,
                            help='For a database with nobody in it: a new company, or the demo data')

    def handle(self, *args, **opts):
        from apps.core.models import Contact
        from apps.communications.services.attention import raise_with_emails
        from apps.core.services import invitation
        from common.levels import EMPLOYEE_LEVEL
        at_terminal = sys.stdin.isatty()
        if not opts['link'] and not at_terminal:
            raise CommandError('add_owner takes the password from a person at a terminal. Run it in a '
                               'shell on the server, or add --link to print a one-time link instead.')
        ask = self._ask if at_terminal else self._missing
        email = Contact.objects.normalize_email((opts['email'] or ask('email', 'Email')).strip()).lower()
        if email.count('@') != 1:
            raise CommandError(f'"{email}" is not an email address.')
        if opts['link']:
            portal = (getattr(settings, 'PORTAL_URL', '') or '').strip()
            if not portal or (not settings.DEBUG and ('localhost' in portal or '127.0.0.1' in portal)):
                raise CommandError(f'PORTAL_URL is "{portal}": set it in .env to the address people open '
                                   'this instance at (for example https://name.webclerk.com), so the link works.')

        if not Contact.objects.exclude(role='agent').exists():
            self._fill(opts['data'], at_terminal)

        contact = Contact.objects.filter(email__iexact=email).first() or self._by_email_record(email)
        if contact is None:
            first = (opts['first'] or ask('first', 'First name')).strip()
            last = (opts['last'] or ask('last', 'Last name')).strip()
            contact = Contact.objects.create_superuser(email=email, name_first=first, name_last=last,
                                                       security_level=EMPLOYEE_LEVEL)
            self.stdout.write(f'Created {first} {last} (contact {contact.pk}): superuser, role admin.')
        else:
            if contact.role == 'agent':
                raise CommandError(f'{email} is an agent login (contact {contact.pk}), not a person. '
                                   'Give the address of the person who owns this installation.')
            contact.is_superuser = contact.is_staff = contact.is_active = True
            contact.role = contact.role if contact.role in invitation.OWN_PEOPLE_ROLES else 'admin'
            fields = ['is_superuser', 'is_staff', 'is_active', 'role']
            if not contact.email:
                # Its sign-in address was removed, and this one is still on its Email record. Whoever may write that
                # record is not who is at this shell, so no password from before opens a superuser: a new one is chosen.
                contact.email = email
                contact.set_unusable_password()
                fields += ['email', 'password']
                self.stdout.write(f'Contact {contact.pk} had no sign-in address: {email} is it again. A new password is needed.')
            contact.save(update_fields=fields)
            raise_with_emails(contact, EMPLOYEE_LEVEL)
            self.stdout.write(f'Contact {contact.pk} ({email}) is now a superuser, role {contact.role}.')
            if invitation.has_login(contact) and not opts['link']:
                # At a terminal (checked above). Nothing is reset unless the person says so.
                answer = input('They have a password. Choose a new one now? y or n [n]: ').strip().lower()
                if answer not in ('y', 'yes'):
                    self.stdout.write('They keep the password they have. (To let them choose a new one '
                                      'themselves, run this again with --link.)')
                    return

        if opts['link']:
            days = max(1, int(getattr(settings, 'PASSWORD_RESET_TIMEOUT', 259200)) // 86400)
            who = contact.name_first or email
            if invitation.has_login(contact):
                self.stdout.write(f'One-time link to choose a NEW password, good for {days} days. The password '
                                  f'{who} has now keeps working until the link is used; once it is used, the '
                                  f'old password stops working and every open session ends. Give it only to {who}:')
            else:
                self.stdout.write(f'One-time link, good for {days} days. Give it only to {who}:')
            self.stdout.write(invitation.link_for(contact))
            return
        self._type_password(contact)
        self.stdout.write(f'Password set. {contact.name_first} signs in at {getattr(settings, "PORTAL_URL", "") or "the sign-in page"}.')

    @staticmethod
    def _by_email_record(email):
        """The contact that has this address on an Email record and not as its login, or None."""
        from apps.core.models import Contact
        contact = Contact.objects.filter(emails__email__iexact=email).order_by('pk').first()
        if contact is not None and contact.email:
            raise CommandError(f'{email} is another address of contact {contact.pk}, who signs in as {contact.email}. '
                               f'Run this again with {contact.email}, or with an address no contact has.')
        return contact

    def _ask(self, _name, label):
        value = input(f'{label}: ').strip()
        if not value:
            raise CommandError(f'{label} is needed.')
        return value

    def _missing(self, name, _label):
        raise CommandError(f'Give --{name} (nobody is at a terminal to ask).')

    def _fill(self, kind, at_terminal):
        """Nobody is in this database yet: a new company, or the demo data (install.sh's question)."""
        from apps.core.services import data_set
        said = 'demo' if data_set.server_kind() == 'demo' else 'company'
        if kind is None and at_terminal:
            answer = input(f'Nobody is in this database yet. A new company, or the demo data? '
                           f'company or demo [{said}]: ').strip().lower()
            kind = answer or said
        kind = kind or said
        if kind not in KINDS:
            raise CommandError(f'Answer company or demo, not "{kind}".')
        if kind != said:
            raise CommandError(
                f'You answered {kind}, but this server was installed for {"demo" if said == "demo" else "a real company"} '
                f'(DATA_SET_KIND in backend/.env). The two must agree, or no email is sent and the screens '
                f'name the wrong kind of data. Change DATA_SET_KIND and build the screens again, or answer {said}.')
        if kind == 'demo':
            # The data and what it is called go in together: loaded without the mark, a new demo
            # was treated as live until someone ran mark_data_set (browser pass 2026-12-26,
            # defect 5). mark_data_set writes only the kind .env names (data_set.server_kind).
            from django.db import transaction
            self.stdout.write('Loading the demo data...')
            with transaction.atomic():
                call_command('mark_data_set', said, apply=True, stdout=self.stdout)
                call_command('load_demo_data', stdout=self.stdout)      # runs only on data so marked
                if not data_set.is_demo():
                    raise CommandError('The demo data replaced the company profile\'s demo mark. Nothing was loaded.')
        else:
            self.stdout.write('A new company: no sample data is loaded.')

    def _type_password(self, contact):
        from django.contrib.auth.password_validation import validate_password
        from django.core.exceptions import ValidationError
        for _ in range(3):
            first = getpass.getpass('Password: ')
            if first != getpass.getpass('Password again: '):
                self.stderr.write('The two did not match.')
                continue
            try:
                validate_password(first, user=contact)
            except ValidationError as e:
                self.stderr.write(' '.join(e.messages))
                continue
            contact.set_password(first)
            contact.save(update_fields=['password'])
            return
        raise CommandError(f'No password was set. Contact {contact.pk} is a superuser with no way in '
                           'yet: run this again.')
