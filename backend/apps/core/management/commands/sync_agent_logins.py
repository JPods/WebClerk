"""sync_agent_logins — make the database match .env for Alice, Andi and Athena.

Every WebClerk instance has three agent logins (role 'agent'). .env is the source
(ALICE_WC_*, ANDI_WC_*, ATHENA_WC_* — written by init_instance_env); this command
creates or repairs the three Contacts: active, role 'agent', not a superuser, password set, and with
their emails at level 4 (common.levels.EMPLOYEE_LEVEL, Q752), so employees read them.
Run it at install and at every deploy; after a database restore it brings the agents
back. Without an LLM (OLLAMA_BASE_URL empty) they are passengers — they still log in.

On a demo with nobody in it yet, the owner comes first: add_owner loads the demo data there, and its
records keep their ids. A login made before it took contact 1, and the data could not be loaded.

Usage:
    python manage.py sync_agent_logins
"""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

AGENTS = (('Alice', 'ALICE_WC_EMAIL', 'ALICE_WC_PASSWORD'),
          ('Andi', 'ANDI_WC_EMAIL', 'ANDI_WC_PASSWORD'),
          ('Athena', 'ATHENA_WC_EMAIL', 'ATHENA_WC_PASSWORD'))


class Command(BaseCommand):
    help = 'Create or repair the Alice and Andi agent logins from .env'

    def handle(self, *args, **opts):
        from apps.communications.services.attention import raise_with_emails
        from apps.core.models import Contact
        from common.levels import EMPLOYEE_LEVEL
        missing = [k for _, e, p in AGENTS for k in (e, p) if not getattr(settings, k, '')]
        if missing:
            raise CommandError(f'.env is missing {", ".join(missing)} — run: manage.py init_instance_env')
        from apps.core.services import data_set
        if data_set.server_kind() == 'demo' and not Contact.objects.exclude(role='agent').exists():
            raise CommandError('Nobody is in this demo database yet. Make the owner first (manage.py add_owner): '
                               'that loads the demo data, whose records keep their ids, and an agent login made '
                               'before it would take the first. Then run this again.')
        passenger = not settings.OLLAMA_BASE_URL
        with transaction.atomic():
            for name, email_key, password_key in AGENTS:
                email = getattr(settings, email_key).strip().lower()
                password = getattr(settings, password_key)
                contact = Contact.objects.filter(email__iexact=email).first()
                created = contact is None
                if created:
                    contact = Contact.objects.create_user(email=email, name_first=name, name_last='',
                                                          role='agent', source_name='instance agent',
                                                          security_level=EMPLOYEE_LEVEL)
                changed = []
                if contact.role != 'agent':
                    contact.role = 'agent'; changed.append('role')
                if contact.is_superuser:                    # an agent is never a superuser (Q574)
                    contact.is_superuser = False; changed.append('superuser flag taken off')
                if not contact.is_active:
                    contact.is_active = True; changed.append('is_active')
                if not contact.check_password(password):
                    contact.set_password(password); changed.append('password')
                if changed:
                    contact.save()
                if raise_with_emails(contact, EMPLOYEE_LEVEL):
                    changed.append(f'security level {EMPLOYEE_LEVEL}')
                state = 'created' if created else ('repaired: ' + ', '.join(changed) if changed else 'ok')
                self.stdout.write(f'  {name:6} {email}  {state}')
        self.stdout.write(f'  LLM: {"none — the agents are passengers" if passenger else settings.OLLAMA_BASE_URL}')
        from apps.sync.services.connections import ConnectionNotOwned, wchq_relationship
        try:
            state = 'relationship active' if wchq_relationship() else 'mute (no active wchq-conn-upstream)'
        except ConnectionNotOwned as e:
            state = f'mute: {e}'
        self.stdout.write(f'  WC_HQ: {state}')
