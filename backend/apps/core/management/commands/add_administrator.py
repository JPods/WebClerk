"""add_administrator — give a person an administrator login and print their one-time sign-in link.

A fresh install has only the agent logins (sync_agent_logins); nothing made a person (install
rehearsal, 2026-12-12). This makes one: an active contact with role 'admin', no password, and the
same single-use link an invitation emails (services/invitation.link_for). No email is sent: a new
instance has no mail settings yet, so whoever installs hands the link over themselves.

The contact is not a Django superuser. The link works once and expires after
settings.PASSWORD_RESET_TIMEOUT; run the command again for a new one. A person who has already
chosen a password is left alone and told to use "forgot password".

Usage:
    python manage.py add_administrator --email pat@example.com --first Pat --last Lee
"""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Create an administrator login and print a one-time link to choose a password"

    def add_arguments(self, parser):
        parser.add_argument('--email', required=True)
        parser.add_argument('--first', required=True, help='First name')
        parser.add_argument('--last', required=True, help='Last name')

    def handle(self, *args, **opts):
        from apps.core.models import Contact
        from apps.core.services import invitation

        email = Contact.objects.normalize_email(opts['email'].strip()).lower()
        if email.count('@') != 1:
            raise CommandError(f'"{opts["email"]}" is not an email address.')
        portal = (getattr(settings, 'PORTAL_URL', '') or '').strip()
        if not portal or (not settings.DEBUG and ('localhost' in portal or '127.0.0.1' in portal)):
            raise CommandError(f'PORTAL_URL is "{portal}": set it in .env to the address people open '
                               'this instance at (for example https://name.webclerk.com), so the link works.')

        contact = Contact.objects.filter(email__iexact=email).first()
        if contact is None:
            contact = Contact.objects.create_user(
                email=email, name_first=opts['first'].strip(), name_last=opts['last'].strip(),
                role='admin', is_active=True)
            self.stdout.write(f'Created {contact.name_first} {contact.name_last} (contact {contact.pk}), role admin.')
        else:
            if invitation.has_login(contact):
                raise CommandError(f'{email} already has a password (contact {contact.pk}). '
                                   'They sign in, or use "forgot password".')
            changed = [f for f, v in (('role', 'admin'), ('is_active', True)) if getattr(contact, f) != v]
            for f in changed:
                setattr(contact, f, 'admin' if f == 'role' else True)
            if changed:
                contact.save(update_fields=changed)
            self.stdout.write(f'Contact {contact.pk} exists; role admin, active.')

        days = max(1, int(getattr(settings, 'PASSWORD_RESET_TIMEOUT', 259200)) // 86400)
        self.stdout.write(f'One-time link, good for {days} days. Give it only to {contact.name_first}:')
        self.stdout.write(invitation.link_for(contact))
