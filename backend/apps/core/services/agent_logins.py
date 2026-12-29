"""Which contact is Alice, Andi or Athena on this installation: the one reader.

Some doors open for one agent only: Athena clears a held document, Alice and Athena approve an
import, Andi reports the server's readings. Each of them once compared the login's email with an
address in .env, and an address moves from contact to contact: a warehouse login moved Athena's
away, took it, and was Athena (review of fix/s2-doors, R1). The identity is now a mark on the
contact itself, which no save writes:

    config.agent = {"key": "alice" | "andi" | "athena"}

`manage.py sync_agent_logins` (every install and deploy) writes it, from .env, and core migration
0123 writes it on an installation that had its logins before the mark. The save door keeps the
leaf whoever sends it (save.SERVER_KEPT_LEAVES, never unlocked), and no package carries it.

A mark counts only on an active contact with role agent that is no superuser, and only when one
contact has it: with two, nobody is that agent until sync_agent_logins has run.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

#: key -> the name of its settings: <PREFIX>_EMAIL and <PREFIX>_PASSWORD, written by init_instance_env.
AGENTS = {'alice': 'ALICE_WC', 'andi': 'ANDI_WC', 'athena': 'ATHENA_WC'}


def agent_key(contact) -> str:
    """The mark this contact carries, whatever its state; '' when none. For guarding the record."""
    config = getattr(contact, 'config', None)
    mark = config.get('agent') if isinstance(config, dict) else None
    key = mark.get('key') if isinstance(mark, dict) else None
    return key if isinstance(key, str) and key in AGENTS else ''


def is_agents_login(contact) -> bool:
    """This contact is an agent's: it has the role, marked or not, or it carries a mark. Guarded as an
    admin's is (change_denial). A login with the role alone opens no door kept for one agent, but its role
    works operations and reads what no warehouse login reads, and most of an installation's agent logins
    are made by hand and never marked (review of fix/gates, must-fix 1)."""
    return (getattr(contact, 'role', '') or '').strip().lower() == 'agent' or bool(agent_key(contact))


def marked(key: str):
    """The contacts that carry the mark, oldest first."""
    from apps.core.models import Contact
    return Contact.objects.filter(config__agent__key=key).order_by('pk')


def agent_login(key: str):
    """This installation's Alice, Andi or Athena: the contact, or None."""
    if key not in AGENTS:
        raise KeyError(f'{key!r} is no agent of ours: {", ".join(AGENTS)}')
    rows = list(marked(key)[:2])
    if len(rows) > 1:
        logger.error('More than one contact is marked as the agent %s, so none is taken for it. '
                     'Run: manage.py sync_agent_logins', key)
        return None
    contact = rows[0] if rows else None
    if contact is None or not contact.is_active or contact.role != 'agent' or contact.is_superuser:
        return None
    return contact


def is_agent_login(user, key: str) -> bool:
    """This signed-in login is that agent. The stored row answers, never the instance in hand."""
    pk = getattr(user, 'pk', None)
    if not pk or not getattr(user, 'is_authenticated', False):
        return False
    held = agent_login(key)
    return held is not None and held.pk == pk


def env_address(key: str) -> str:
    """The address .env gives this agent, in lower case; '' when it gives none."""
    from django.conf import settings
    return (getattr(settings, f'{AGENTS[key]}_EMAIL', '') or '').strip().lower()


def reserved_for(address: str) -> str:
    """The agent whose address in .env this is; '' for any other address."""
    address = (address or '').strip().lower()
    return next((key for key in AGENTS if address and env_address(key) == address), '')


def edit_denial(actor, contact_id) -> str:
    """change_denial for a verb on the contact record itself, a save or a command (asked by
    role_filter.edit_refusal, the one row rule of both). The agent's own login passes here: what it
    may not change of its own is refused field by field. A Connection is nobody's admin."""
    from apps.core.models import Contact
    from apps.core.services.door import as_actor
    actor = as_actor(actor)
    user = None if actor.kind == 'sync' else actor.user
    if user is not None and getattr(user, 'pk', None) == contact_id:
        return ''
    contact = Contact.objects.filter(pk=contact_id).only('id', 'config', 'role').first()
    return change_denial(user, contact) if contact is not None else ''


def change_denial(user, contact) -> str:
    """Why this user may not change this agent's login; '' when they may, or it is no agent's.

    An agent's login (is_agents_login: the role, marked or not) is the installation's own, and the
    role is given what no other staff role has. So an admin or a superuser changes it, by their own role, and
    nobody else: not staff, not a login from outside, and not the agent, where a person may change
    their own (Q812). The agent's own login keeps its own preferences; its address, password, role
    and level are asked of save_view.login_address_denial and _contact_account_denial."""
    if not is_agents_login(contact):
        return ''
    from apps.core.services.access import own_role
    if own_role(user) in ('admin', 'superuser'):
        return ''
    return ("This is an agent's login, part of this installation. Only an admin or a superuser changes "
            "it; ask one.")
