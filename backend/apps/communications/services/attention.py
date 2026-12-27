"""The attention on a phone, email, address, domain or touch is its contact's (Bill, 2026-11-28).

Stored on the record so a list shows who the number or address belongs to without loading the
contact. One writer each way: the record takes it on save (take_attention, called by each model's save), and a contact
whose attention changes carries it to its records (Contact.save).
"""
from __future__ import annotations

from typing import Optional

from django.db.models import F


def contact_attention(contact_id) -> Optional[str]:
    """The contact's attention; None when there is no contact to copy from."""
    if not contact_id:
        return None
    from apps.core.models import Contact
    value = Contact.objects.filter(pk=contact_id).values_list('attention', flat=True).first()
    return None if value is None else (value or '')[:100]


def level_with_contact(own, contact_level) -> int:
    """The level of a record that a contact owns: at least the contact's. The one rule: a new
    record (take_level), one a contact claims (Contact, contact_maintenance), and raise_installed_levels.
    Left at the column's default, 0, an address was hidden from the staff who may correct it (Q659)."""
    return max(own or 0, contact_level or 0)


def raise_with_emails(contact, level: int) -> bool:
    """A contact below ``level``, and its email records below it, are raised to it; True when the contact
    was. For the owner and the agent logins (add_owner, sync_agent_logins), whose records an installation
    made at 0 before Q752. Nothing is lowered."""
    from apps.communications.models import Email
    Email.objects.filter(contact_id=contact.pk, security_level__lt=level).update(security_level=level)
    if contact.security_level >= level:
        return False
    contact.security_level = level
    contact.save(update_fields=['security_level'])
    return True


def take_level(record) -> None:
    """Before a new email, phone, address or domain saves: as visible as its contact, whoever writes it.
    A later save changes no level: what somebody hid stays hidden."""
    if record._state.adding and record.contact_id:
        record.security_level = level_with_contact(record.security_level, record.contact.security_level)


def take_attention(record, kwargs: dict) -> None:
    """Before a record saves: its attention becomes its contact's. A record with no contact
    keeps what it has. A partial save (update_fields) writes the attention as well."""
    attention = contact_attention(getattr(record, 'contact_id', None))
    if attention is None or record.attention == attention:
        return
    record.attention = attention
    fields = kwargs.get('update_fields')
    if fields is not None and 'attention' not in fields:
        kwargs['update_fields'] = [*fields, 'attention']


def follow_attention(contact_id, attention) -> int:
    """Carry a contact's attention to its communication records; returns the rows changed.

    The version moves with it, so a form holding one of them reloads before it saves.
    """
    if not contact_id:
        return 0
    from apps.communications.models import Address, Domain, Email, Phone, Touch
    value = (attention or '')[:100]
    changed = 0
    for model in (Phone, Email, Address, Domain, Touch):
        changed += (model.objects.filter(contact_id=contact_id).exclude(attention=value)
                    .update(attention=value, version=F('version') + 1))
    return changed
