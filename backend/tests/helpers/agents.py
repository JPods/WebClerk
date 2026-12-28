"""An installation's Alice, Andi or Athena in a test: the mark sync_agent_logins writes on her contact."""


def mark(key: str) -> dict:
    """config= for a contact that is this agent (core/services/agent_logins.py)."""
    return {'agent': {'key': key}}


def role_or_mark(email: str) -> dict:
    """The mark when the address begins with an agent's name (alice@..., athena@...), else {}."""
    from apps.core.services.agent_logins import AGENTS
    name = email.split('@')[0]
    return mark(name) if name in AGENTS else {}
