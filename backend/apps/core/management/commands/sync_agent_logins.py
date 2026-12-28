"""sync_agent_logins — make the database match .env for Alice, Andi and Athena.

Every WebClerk instance has three agent logins (role 'agent'). .env is the source
(ALICE_WC_*, ANDI_WC_*, ATHENA_WC_* — written by init_instance_env); this command
creates or repairs the three Contacts: active, role 'agent', not a superuser, password set, and with
their emails at level 4 (common.levels.EMPLOYEE_LEVEL, Q752), so employees read them.
Run it at install and at every deploy; after a database restore it brings the agents
back. Without an LLM (OLLAMA_BASE_URL empty) they are passengers — they still log in.

Whatever it repairs, it ends that login's sessions: one opened as Athena before the repair still renewed
itself and still cleared held files (core/services/sessions.py). The agent signs in again.

Each of the three carries a mark, config.agent, and the doors that open for one agent only read the
mark, never the address (core/services/agent_logins.py). This command writes it. An agent is found
by its mark first, so a database copied from another installation has its three logins given this
installation's addresses and passwords; one made before the mark is found by its address. A person's
contact at an agent's address is never made into the agent: the command stops and names it.

On a demo with nobody in it yet, the owner comes first: add_owner loads the demo data there, and its
records keep their ids. A login made before it took contact 1, and the data could not be loaded.

Usage:
    python manage.py sync_agent_logins
"""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.core.services.agent_logins import AGENTS, agent_key, env_address, marked
from apps.core.services.sessions import end_sessions


def _contact_of(key: str, email: str):
    """(the contact that is this agent, or None; the ones wrongly marked as it too)."""
    from apps.core.models import Contact
    rows = list(marked(key))
    here = Contact.objects.filter(email__iexact=email).first()
    contact = next((c for c in rows if here is not None and c.pk == here.pk), None) or (rows[0] if rows else None)
    if here is not None and (contact is None or contact.pk != here.pk):
        if agent_key(here) or here.role != 'agent' or contact is not None:
            raise CommandError(
                f'Contact #{here.pk} (role {here.role or "none"}) has the address .env gives {key.title()}, and is '
                f'not {key.title()}\'s login. Nothing was changed. Find out how it got the address, give that contact '
                f'another one, then run this again.')
        contact = here                       # made before the mark
    return contact, [c for c in rows if c.pk != contact.pk]


class Command(BaseCommand):
    help = 'Create or repair the Alice and Andi agent logins from .env'

    def handle(self, *args, **opts):
        from apps.communications.services.attention import raise_with_emails
        from apps.core.models import Contact
        from common.levels import EMPLOYEE_LEVEL
        missing = [f'{prefix}_{part}' for prefix in AGENTS.values() for part in ('EMAIL', 'PASSWORD')
                   if not getattr(settings, f'{prefix}_{part}', '')]
        if missing:
            raise CommandError(f'.env is missing {", ".join(missing)} — run: manage.py init_instance_env')
        from apps.core.services import data_set
        if data_set.server_kind() == 'demo' and not Contact.objects.exclude(role='agent').exists():
            raise CommandError('Nobody is in this demo database yet. Make the owner first (manage.py add_owner): '
                               'that loads the demo data, whose records keep their ids, and an agent login made '
                               'before it would take the first. Then run this again.')
        passenger = not settings.OLLAMA_BASE_URL
        with transaction.atomic():
            for key, prefix in AGENTS.items():
                name, email = key.title(), env_address(key)
                password = getattr(settings, f'{prefix}_PASSWORD')
                contact, others = _contact_of(key, email)
                for other in others:
                    other.config = {k: v for k, v in other.config.items() if k != 'agent'}
                    other.save(update_fields=['config', 'dt_modified'])
                    end_sessions(other.pk, f'was marked as {name} too')
                    self.stdout.write(f'  {name:6} contact #{other.pk} was marked as {name} too: mark taken off')
                created = contact is None
                if created:
                    contact = Contact.objects.create_user(email=email, name_first=name, name_last='',
                                                          role='agent', source_name='instance agent',
                                                          security_level=EMPLOYEE_LEVEL,
                                                          config={'agent': {'key': key}})
                changed = []
                was = (contact.email or '').strip().lower()
                if was != email:
                    contact.email = email; changed.append('address')
                if agent_key(contact) != key:
                    contact.config = {**(contact.config or {}), 'agent': {'key': key}}; changed.append(f'marked as {name}')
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
                    end_sessions(contact.pk, f'{name}: ' + ', '.join(changed))
                if was and was != email:             # else it is a second address, and could become the login
                    contact.emails.filter(email__iexact=was).delete()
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
