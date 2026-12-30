"""A document's email sent because a person asked, for one document or the records they selected (Bill, Q835:
"Add a report to send emails from transaction models as a manual event").

The Report records RPT-<MODEL>-EMAIL carry the action: the Reports dialog of a list sends what is selected,
and a document's own Reports menu sends that document.

    POST /wcapi/<model>/<id>/email_document/                              one document
    POST /wcapi/_manage/  {action: email_documents, params: {model, ids}}   several, each through that command

The letter and the way out are the automatic email's (notify_email.py): the same words, the same people, the one
mail Connection, and on demo data the sender's own address only. The company's switches for automatic email do not
stop it. A purchase has no email of its own, so it is not here.

What was sent is on the document, in comments.public, as for every document email (notify_email.py).
"""
from __future__ import annotations

from typing import Any, Dict, List

from django.db import transaction

from apps.core.services.access import EMPLOYEE_ROLES
from apps.core.services.door import Refused
from apps.transactions.services.validate_status import COMPLETING, NEGATING, word

MODELS = ('invoice', 'order', 'quote')
#: Who may email each. A rep: a quote or order that is theirs to work, which is the door's to say, as for every command they
#: run (Bill, Q848: "yes"). An invoice is the employees'.
ROLES = {'invoice': EMPLOYEE_ROLES, **dict.fromkeys(('order', 'quote'), (*EMPLOYEE_ROLES, 'rep'))}
#: One request sends this many at most, so its answer comes back; the list sends a longer selection in parts.
MOST = 10

#: A document in one of these is not sent: a person said wait. Nor is one in ENDED. A blank status, or a word
#: of the company's own, stops nothing.
WAITS = {'on-hold': 'a person put it on hold', 'signoff-request': 'it awaits sign-off'}
#: Negated, or put away (closed, expired, archived). A complete one is sent: a customer asks for a copy of it.
ENDED = NEGATING | COMPLETING - {'complete', 'completed'}
#: Their email says they were released, so a planned one is released first. An order's goes when it is made.
SENT_WHEN_RELEASED = ('invoice', 'quote')


#: Where a person names the document's contact, as the form spells its controls (PartyContacts.tsx). A document made
#: by choosing its customer shows that customer's attention name and email under bill_to and still has no contact of
#: its own: only this choice, or the document it was made from, gives it one (party_fill.take_party_from).
WHERE_THE_CONTACT_IS_CHOSEN = ('Open it, press "contacts ▾" beside bill_to, and press "contact" beside the person it goes to: '
                               'that fills contact_id')


def held(document) -> str:
    """Why this document is not emailed now, or ''. The one answer for an Email report, the unsent list and an automatic
    email (notify_email.notify)."""
    from apps.transactions.services.document_lock import lock_of
    status = word(document.status)
    if status in ENDED:
        return f'its status is {status}, so it has ended'
    if lock_of(document):
        return 'a person locked it by hand. Unlock it first'
    if status == 'planned' and document._meta.model_name in SENT_WHEN_RELEASED:
        return 'it is planned, not released. Release it first'
    return WAITS.get(status, '')


def refusal(document, code: str, why: str) -> Refused:
    name = document._meta.model_name.title()
    return Refused(409, code, f'{name} {document.ida or document.pk} was not emailed: {why}.', {})


def email_document(ctx) -> Dict[str, Any]:
    """Email this document to its contact now. Held or unreleased documents, and one with nobody to send to, are refused."""
    from apps.transactions.services.notify_email import TransactionEmailService as service
    document = ctx.obj
    why = held(document)
    if why:
        raise refusal(document, 'email_held_status', why)
    if not document.contact_id:
        raise refusal(document, 'email_no_contact', f'it names no contact to send it to. {WHERE_THE_CONTACT_IS_CHOSEN}')
    if not service.contact_addresses(document.contact_id):
        raise refusal(document, 'email_no_address', 'its contact has no email address')
    letter = service.letter(document)
    out: Dict[str, Any] = {'sent': False, 'message': ''}
    # After the commit, as every document email goes: a mail server is not waited for with the document locked.
    transaction.on_commit(lambda: out.update(_send(ctx.actor.user_id, document, letter)))
    return out


def _send(person_id, document, letter) -> Dict[str, Any]:
    from apps.sync.services.connections import ConnectionUnavailable
    from apps.transactions.services import unsent_emails
    from apps.transactions.services.notify_email import MAIL_FAILED, log_failed
    from apps.transactions.services.notify_email import TransactionEmailService as service
    model, pk = document._meta.model_name, document.pk
    try:
        outcome = service.send(letter)
        sent, message, failed = outcome.sent, outcome.message, outcome.why == 'not_sent'
    except ConnectionUnavailable as e:
        sent, message, failed = False, f'This WebClerk has no mail Connection it can use: {e}', True
    except Exception as e:  # noqa: BLE001 — said to the person; a mail server's words may hold the address
        log_failed(document, e)
        sent, message, failed = False, f'The mail server did not take it ({type(e).__name__}).', True
    if failed:                  # it waits on the person's list, as an automatic one that failed does (Q836)
        unsent_emails.keep(document, MAIL_FAILED, message)
    if not sent:
        return {'sent': False, 'message': message}
    if person_id:
        unsent_emails.no_longer_waiting(person_id, model, pk)
    return {'sent': True, 'message': ''}


def email_selected(actor, model: str, ids) -> Dict[str, Any]:
    """Each document through its own command, so a refusal on one stops nothing else; the answer is per document."""
    from apps.core.services.record_serialize import visible_queryset
    from apps.core.services.verbs import run_command
    if model not in MODELS:
        raise ValueError(f'No email for {model!r}; there is one for {", ".join(MODELS)}.')
    ids = list(dict.fromkeys(int(i) for i in (ids if isinstance(ids, list) else [ids])))
    if not 0 < len(ids) <= MOST:
        raise ValueError(f'Name 1 to {MOST} documents to email; {len(ids)} were named.')
    named = dict(visible_queryset(model, actor=actor)[1].filter(pk__in=ids).values_list('pk', 'ida'))
    sent: List[dict] = []
    refused: List[dict] = []
    for pk in ids:
        row = {'id': pk, 'ida': named.get(pk) or ''}
        try:
            result = run_command(actor, 'email_document', model, pk, {})
        except Refused as e:
            refused.append({**row, 'code': e.code, 'message': e.message})
            continue
        if result['sent']:
            sent.append(row)
        else:
            refused.append({**row, 'code': 'not_sent', 'message': result['message']})
    said = f'{len(sent)} emailed' + (f', {len(refused)} not' if refused else '')
    if len(ids) == 1:
        said = refused[0]['message'] if refused else f'{model.title()} {sent[0]["ida"] or ids[0]} emailed'
    return {'model': model, 'sent': sent, 'refused': refused, 'message': said}


def register() -> None:
    from apps.core.services.verbs import register_command
    for model in MODELS:
        register_command(model, 'email_document', email_document, roles=ROLES[model], says=('sent', 'message'))
