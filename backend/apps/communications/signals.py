"""A communication record that changes refreshes its contact's cache (Bill, 2026-10-16).

Email, Phone, Address and Domain are edited only in their own records; the contact
keeps pointers and a cache in refs.links (Contact.rebuild_communication_cache). Before
this, the cache was rebuilt only when the contact saved, so editing a phone in its card
left the contact showing the old number. The change now saves the contact itself.

A record moved from one contact to another refreshes both.

The contact's primary Email is also its login (contacts.email, unique): staff enter it in
the email card before the customer has ever signed in. The login follows that record. An
address another contact already has is refused before the save, naming that contact.

Because the login follows the record, whoever may write the record may move the login. So a
save or delete that would move the login of a superuser's or an admin's contact is refused
unless the person acting has the authority the contact's own ``email`` field asks
(save_view.login_address_denial, the one rule; review of fix/w9, change 2). The door asks it
with its actor (communications.behaviours); the signals ask it again with whoever is acting,
so a write that reaches the record by another road is stopped too.
"""
from __future__ import annotations

import threading
from contextlib import contextmanager

from django.db.models import Q
from django.db.models.signals import post_delete, post_save, pre_delete, pre_save


#: Contacts mid-save in this thread. Their own sync makes and claims Email records; those
#: saves rebuild the cache only, so a contact save never saves the contact again.
_saving = threading.local()


@contextmanager
def contact_saving(contact_id, *, made: bool = False):
    """``made``: this save is the one that makes the contact."""
    ids = getattr(_saving, 'ids', None)
    if ids is None:
        ids, _saving.made = set(), set()
        _saving.ids = ids
    ids.add(contact_id)
    if made:
        _saving.made.add(contact_id)
    try:
        yield
    finally:
        ids.discard(contact_id)
        _saving.made.discard(contact_id)


def _refresh(contact_id, *, login: bool = False, given: str = '') -> bool:
    """Save the contact after one of its communication records changed.

    Bill, 2026-10-16: saving a phone, address, domain or email saves its contact too — a
    real save (version, dt_modified), so every reader of the contact sees the change, and
    the form shows it. When the record is an Email, the login moves first, so the
    contact's own sync finds the edited record instead of recreating the old address.

    A login with no address (Q812) takes only ``given``, the address this save has just put on it:
    whoever gave it was asked by refuse_login_move. True when the login is left with none, which the
    last way in as a superuser or an admin never is: whoever's verb is running is refused, and the door's
    transaction takes the write back (save_view.last_sign_in_denial).
    """
    if not contact_id:
        return False
    from apps.core.models import Contact
    contact = Contact.objects.filter(pk=contact_id).first()
    if contact is None:
        return False
    if contact_id in (getattr(_saving, 'ids', None) or ()):
        contact.rebuild_communication_cache()
        return False
    fields = ['dt_modified']
    lost = False
    if login:
        from apps.core.views.save_view import keeps_its_address
        kept = keeps_its_address(contact)
        contact.rebuild_communication_cache()        # a first Email becomes the primary
        address = (contact.primary_communication('email').get('email') or None)
        if kept and not contact.email:
            address = given or None
        lost = bool(kept and contact.email and not address)
        if lost:
            refuse_the_last_way_in(contact)
        if (address or '').lower() != (contact.email or '').lower():
            contact.email = address
            fields.append('email')
    contact.save(update_fields=fields)               # Contact.save rebuilds the cache
    return lost


def refuse_the_last_way_in(contact) -> None:
    """Asked of every verb, whoever runs it. Nobody acting (our own commands and tasks) is not judged."""
    from apps.core.services.door import Refused, acting_actor
    from apps.core.views.save_view import last_sign_in_denial
    why = last_sign_in_denial(contact) if acting_actor() is not None else ''
    if why:
        raise Refused(409, 'last_sign_in_address', why, {'field': 'email', 'contact_id': contact.pk})


def login_contacts_moved(instance, *, deleting: bool = False) -> list:
    """The contacts whose login address this Email save (or delete) would move: the one it was
    the login of, when its address or owner changes or it goes; and the one it would become the
    login of. A contact mid-save is left out: its own save made this write and was judged there.

    On a superuser's, an admin's or an agent's contact every record counts, the login or not: an address
    added or retyped there asks the rule the day it is written (re-review of fix/w9, change A)."""
    from apps.core.models import Contact
    from apps.core.services.agent_logins import is_agents_login
    from apps.core.views.save_view import login_authority
    stored = (type(instance).objects.filter(pk=instance.pk).values_list('contact_id', 'email').first()
              if instance.pk else None)
    old_contact, old_address = stored or (None, '')
    moved = set()
    if deleting:
        if old_contact and _is_login(old_contact, instance.pk):
            moved.add(old_contact)
    else:
        retyped = (old_address or '').strip().lower() != (instance.email or '').strip().lower()
        rehomed = old_contact != instance.contact_id
        if old_contact and (retyped or rehomed) and _is_login(old_contact, instance.pk):
            moved.add(old_contact)
        if instance.contact_id and (retyped or rehomed) and _is_login(instance.contact_id, instance.pk):
            moved.add(instance.contact_id)
        if retyped or rehomed:
            touched = {old_contact, instance.contact_id} - {None} - moved
            moved |= {c.pk for c in Contact.objects.filter(pk__in=touched) if login_authority(c) or is_agents_login(c)}
    moved -= set(getattr(_saving, 'ids', None) or ())
    return list(Contact.objects.filter(pk__in=moved).order_by('pk')) if moved else []


def refuse_login_move(actor, instance, *, deleting: bool = False) -> None:
    """Refuse an Email save or delete that would move a login address the actor has no authority
    over. Nobody acting (our own commands and tasks) and a system actor are not judged; a visitor
    or a Connection is nobody's superuser or admin."""
    if actor is None or not actor.is_guarded:
        return
    from apps.core.services.door import Refused
    from apps.core.views.save_view import login_address_denial
    for contact in login_contacts_moved(instance, deleting=deleting):
        why = login_address_denial(actor.user, contact)
        if why:
            raise Refused(403, 'login_address_guard', why,
                          {'field': 'email', 'contact_id': contact.pk})


def _remember_contact(sender, instance, **kwargs):
    instance._cache_old_contact_id = (
        sender.objects.filter(pk=instance.pk).values_list('contact_id', flat=True).first()
        if instance.pk else None)


def _remember_address(sender, instance, **kwargs):
    """Whether this save puts an address on a contact: a new one, retyped, or brought from elsewhere."""
    stored = sender.objects.filter(pk=instance.pk).values_list('contact_id', 'email').first() if instance.pk else None
    instance._given = stored is None or (stored[0], (stored[1] or '').strip().lower()) != (
        instance.contact_id, (instance.email or '').strip().lower())


def _mark_giver(sender, instance, update_fields=None, **kwargs):
    """Who gave a contact its address is kept on the Email record (services/login_address.py)."""
    from apps.communications.services import login_address
    stored = (sender.objects.filter(pk=instance.pk).values('contact_id', 'email', 'metadata', 'is_verified').first()
              if instance.pk else None)
    changed = login_address.settle(instance, stored,
                                   made_with_contact=instance.contact_id in (getattr(_saving, 'made', None) or ()))
    # A save that names its fields and not these would leave the mark unwritten: _after_save writes it.
    instance._mark_unwritten = bool(changed and update_fields is not None
                                    and not {'metadata', 'comments'} <= set(update_fields))


def _guard_login(sender, instance, **kwargs):
    """An email another contact already has is refused, naming that contact to whoever may read it.

    Bill, 2026-10-16: staff who enter an address already in the database see that contact
    open beside their entry and decide — abandon theirs, or update the existing record.
    The refusal carries the contact's id for that (error.details.contact_id), for a caller who
    could read the contact (refuse_address_in_use). Unowned Email records are not owners; admins
    assign those from the unassigned-email list.
    """
    from django.db.models import Q
    from apps.core.models import Contact
    from apps.core.services.door import Refused, acting_actor
    instance.email = (instance.email or '').strip()
    refuse_login_move(acting_actor(), instance)
    if not instance.contact_id or not instance.email:
        return
    refuse_address_in_use(instance.email, instance.contact_id)


def refuse_address_in_use(address, contact_id, actor=None) -> None:
    """409 email_in_use when a contact other than ``contact_id`` has this address. The one answer,
    for the email card and for the contact's own email.

    The contact that has it is named (in the message and in details.contact_id, which the email
    card opens) only to a caller who could read that contact by the read door, or when no guarded
    caller is acting (our own commands and tasks). Anyone else is told only that the address
    cannot be used here (final review 5: a portal customer changing their own address, or placing
    a unit by serial~assign, was given the other contact's number). The caller is the one whose
    verb is running (door.acting_actor: a contact a command saves as the system is still the
    caller's doing), else ``actor``, the save's own."""
    from apps.core.models import Contact
    from apps.core.services.door import Refused, acting_actor
    address = (address or '').strip()
    if not address:
        return
    caller = acting_actor() or actor
    other = (Contact.objects.filter(Q(email__iexact=address) | Q(emails__email__iexact=address))
             .exclude(pk=contact_id).values_list('id', flat=True).first())
    if not other:
        # An agent's address is kept for it even while no contact has it (not made yet, or moved).
        from apps.core.services.agent_logins import agent_key, reserved_for
        agent = reserved_for(address) if caller is not None and caller.is_guarded else ''
        if agent and agent_key(Contact.objects.filter(pk=contact_id).only('id', 'config').first()) != agent:
            raise Refused(409, 'email_in_use', f'{address} cannot be used here: it is kept for one of this '
                          f'installation\'s agents. Use another address.', {'field': 'email', 'email': address})
        return
    if caller is not None and caller.is_guarded:
        from apps.core.services.record_serialize import visible_queryset
        if not visible_queryset('contact', actor=caller)[1].filter(pk=other).exists():
            raise Refused(409, 'email_in_use',
                          f'{address} cannot be used here: it is already in use. Use another '
                          f'address, or ask us to look into it.',
                          {'field': 'email', 'email': address})
    raise Refused(409, 'email_in_use',
                  f'{address} already belongs to contact #{other}. It is open in '
                  f'another window: abandon this entry, or update that contact.',
                  {'field': 'email', 'email': address, 'contact_id': other})


def _is_login(contact_id, email_pk) -> bool:
    from apps.core.models import Contact
    return Contact.objects.filter(pk=contact_id).filter(
        Q(email_id=email_pk) | Q(email_id__isnull=True)).exists()


def _after_save(sender, instance, **kwargs):
    email = sender.__name__ == 'Email'
    if getattr(instance, '_mark_unwritten', False):
        sender.objects.filter(pk=instance.pk).update(metadata=instance.metadata, comments=instance.comments)
        instance._mark_unwritten = False
    old = getattr(instance, '_cache_old_contact_id', None)
    _refresh(instance.contact_id,
             login=email and bool(instance.contact_id) and _is_login(instance.contact_id, instance.pk),
             given=(instance.email or '') if email and instance._given else '')
    if old and old != instance.contact_id and _refresh(old, login=email):
        instance._left_without_address = old


def _remember_login(sender, instance, **kwargs):
    from apps.core.services.door import acting_actor
    refuse_login_move(acting_actor(), instance, deleting=True)
    instance._was_login = bool(instance.contact_id) and _is_login(instance.contact_id, instance.pk)


def _after_delete(sender, instance, **kwargs):
    if _refresh(instance.contact_id, login=getattr(instance, '_was_login', False)):
        instance._left_without_address = instance.contact_id


def register_communication_signals() -> None:
    from apps.communications.models import Address, Domain, Email, Phone
    for model in (Email, Phone, Address, Domain):
        uid = f'comm-cache-{model.__name__}'
        pre_save.connect(_remember_contact, sender=model, dispatch_uid=f'{uid}-pre')
        if model is Email:
            pre_save.connect(_remember_address, sender=model, dispatch_uid=f'{uid}-given')
            pre_save.connect(_guard_login, sender=model, dispatch_uid=f'{uid}-login')
            pre_save.connect(_mark_giver, sender=model, dispatch_uid=f'{uid}-giver')
            pre_delete.connect(_remember_login, sender=model, dispatch_uid=f'{uid}-was-login')
        post_save.connect(_after_save, sender=model, dispatch_uid=f'{uid}-post')
        post_delete.connect(_after_delete, sender=model, dispatch_uid=f'{uid}-delete')
