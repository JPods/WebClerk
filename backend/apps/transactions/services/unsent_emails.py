"""Document emails that did not go by themselves, kept for the person who caused them until they
send or dismiss each one (Bill, 2026-12-20, Q442 and Q443): the mail server failed, for an automatic
email or one sent from a report, or the cash is not money received from a customer. An email the company
has turned off is not here (Bill, Q836).

They are on that person's own contact, ``metadata.unsent_emails``: {model, id, ida, why, detail,
dt}, one for each document, so a page reload or another computer shows the same list and an email
leaves it once. The addresses are not stored; they are read from the document when shown and again
when sent. The list holds the newest ``KEPT``; older ones are counted in ``unsent_emails_older``
and said on screen, never dropped in silence.

A portal customer and an agent are told nothing: the first is not the company's staff, and nobody
reads the second's screen. The server log has those.

    POST /wcapi/contact/<me>/unsent_emails/                 the list; writes nothing
    POST /wcapi/contact/<me>/send_email/    {model, record_id}     send this one
    POST /wcapi/contact/<me>/dismiss_email/ {model, record_id}     or {all: true}
"""
from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional

from django.db import transaction

from apps.core.services.door import Refused

logger = logging.getLogger(__name__)

LIST, OLDER = 'unsent_emails', 'unsent_emails_older'
KEPT = 100
#: The code caused_by.tell carries to the browser, which then reads the list.
TOLD = 'kept_to_send'
MODELS = ('quote', 'order', 'invoice', 'cash')


def _told(person_id: Optional[int]) -> bool:
    from apps.core.models import Contact
    from apps.core.services.access import is_portal
    from apps.core.services.door import Actor
    from apps.transactions.services.notify_email import is_agent
    person = Contact.objects.filter(pk=person_id).first() if person_id else None
    return person is not None and not is_agent(person) and not is_portal(Actor(user=person))


def _change(person_id: int, work) -> Any:
    """``work(entries, metadata)`` on this person's list, under their row's lock. Written without
    a save: it is not a change to the contact, and must not make their open form out of date."""
    from apps.core.models import Contact
    with transaction.atomic():
        metadata = Contact.objects.select_for_update().values_list('metadata', flat=True).get(pk=person_id) or {}
        entries = list(metadata.get(LIST) or [])
        out = work(entries, metadata)
        metadata[LIST] = entries
        Contact.objects.filter(pk=person_id).update(metadata=metadata)
    return out


def _take(entries: List[dict], model: str, record_id) -> Optional[dict]:
    """Out of the list, and what it was."""
    for n, entry in enumerate(entries):
        if (entry['model'], str(entry['id'])) == (model, str(record_id)):
            return entries.pop(n)
    return None


def _put(person_id: int, entry: dict) -> None:
    def work(entries, metadata):
        _take(entries, entry['model'], entry['id'])       # the newest reason stands
        entries.insert(0, entry)
        if len(entries) > KEPT:
            metadata[OLDER] = int(metadata.get(OLDER) or 0) + len(entries) - KEPT
            del entries[KEPT:]
    _change(person_id, work)


def no_longer_waiting(person_id: int, model: str, record_id) -> None:
    """This document was emailed another way (email_documents.py), so it is not offered to be sent again."""
    _change(person_id, lambda entries, _metadata: _take(entries, model, record_id))


def keep(record, why: str, detail: str) -> None:
    from apps.core.services import caused_by
    person = caused_by.person_id()
    name = record._meta.model_name
    logger.warning('[MAIL] %s %s: email not sent (%s)', name, record.pk, why)
    if not _told(person):
        return
    _put(person, {'model': name, 'id': record.pk, 'ida': str(record.ida or record.pk), 'why': why,
                  'detail': detail, 'dt': int(time.time() * 1000)})
    caused_by.tell(TOLD, detail)


# ── the commands ─────────────────────────────────────────────────────

def _me(ctx) -> int:
    if ctx.actor.user_id is None or ctx.obj.pk != ctx.actor.user_id:
        raise Refused(403, 'not_your_emails', 'Unsent emails are shown to the person who caused them.', {})
    return ctx.actor.user_id


def _record(entry: dict):
    from django.apps import apps
    return apps.get_model('transactions', entry['model']).objects.filter(pk=entry['id']).first()


def _letter(entry: dict):
    from apps.transactions.services.notify_email import TransactionEmailService
    record = _record(entry)
    return TransactionEmailService.letter(record) if record is not None else None


def _shown(entry: dict) -> Dict[str, Any]:
    letter = _letter(entry)
    return {**entry, 'to': letter.to if letter else [], 'subject': letter.subject if letter else ''}


def _answer(person_id: int) -> Dict[str, Any]:
    from apps.core.models import Contact
    metadata = Contact.objects.values_list('metadata', flat=True).get(pk=person_id) or {}
    return {'id': person_id, 'emails': [_shown(e) for e in metadata.get(LIST) or []],
            'older': int(metadata.get(OLDER) or 0)}


def unsent_emails(ctx) -> Dict[str, Any]:
    """The signed-in person's document emails that did not go, newest first. Writes nothing."""
    return _answer(_me(ctx))


def send_email(ctx) -> Dict[str, Any]:
    """Sends one email from the person's unsent list. Taken off the list first, so a second press, or a second window, finds nothing to send. It
    is sent after the commit, as a card is charged, and put back when it did not go. One that may not be emailed now
    (email_documents.held) is refused and stays on the list."""
    me = _me(ctx)
    entry = _change(me, lambda entries, _m: _take(entries, str(ctx.data.get('model')), ctx.data.get('record_id')))
    if entry is None:
        raise Refused(409, 'not_waiting', 'That email is no longer waiting: it was sent or dismissed.', {})
    from apps.transactions.services.email_documents import held, refusal
    record = _record(entry)
    why = held(record) if record is not None else ''
    if why:
        raise refusal(record, 'email_held_status', why)
    out: Dict[str, Any] = {'id': me}

    def send() -> None:
        from apps.transactions.services.notify_email import TransactionEmailService
        sent, message = False, ''
        try:
            letter = _letter(entry)
            if letter is None:
                message = f'{entry["model"].title()} {entry["ida"]} has nobody to send an email to now, or was deleted.'
            else:
                outcome = TransactionEmailService.send(letter)
                sent, message = outcome.sent, outcome.message
        except Exception as e:  # noqa: BLE001 — said on screen, and the email is put back
            logger.error('Email for %s %s failed: %s', entry['model'], entry['id'], e, exc_info=True)
            message = 'The email could not be sent. The server log has the reason.'
        if not sent:
            _put(me, entry)
        out.update(_answer(me), sent=sent, message=message)
    transaction.on_commit(send)
    return out


def dismiss_email(ctx) -> Dict[str, Any]:
    """Takes one email, or all of them, off the person's unsent list without sending."""
    me = _me(ctx)

    def work(entries, metadata):
        if ctx.data.get('all') is True:
            entries.clear()
            metadata.pop(OLDER, None)
        else:
            _take(entries, str(ctx.data.get('model')), ctx.data.get('record_id'))
    _change(me, work)
    return _answer(me)


def register() -> None:
    from apps.core.services.verbs import register_command
    from apps.core.services.verbs import Holds
    # The caller's own list (the command refuses any other contact): what they caused and why it waits.
    letters = Holds('contact', says=('model', 'id', 'ida', 'why', 'detail', 'dt', 'to', 'subject'))
    for verb, base, posts in (('unsent_emails', unsent_emails, ()), ('dismiss_email', dismiss_email, ()),
                              ('send_email', send_email, MODELS)):       # the sent line in its comments.public
        # one's own contact, which an employee may not edit; the command refuses any other
        register_command('contact', verb, base, says=('older', 'sent', 'message'), holds={'emails': letters}, posts=posts,
                         admit=lambda actor: actor.kind in ('user', 'staff') and bool(actor.user_id))
