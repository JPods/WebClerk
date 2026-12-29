"""A document's email sent because a person asked, for one document or the records they selected (Bill, Q835:
"Add a report to send emails from transaction models as a manual event").

The Report records RPT-<MODEL>-EMAIL carry the action: the Reports dialog of a list sends what is selected,
and a document's own Reports menu sends that document.

    POST /wcapi/<model>/<id>/email_document/                              one document
    POST /wcapi/_manage/  {action: email_documents, params: {model, ids}}   several, each through that command

The letter and the way out are the automatic email's (notify_email.py): the same words, the same people, the one
mail Connection, and on demo data the sender's own address only. The company's switches for automatic email do not
stop it. A purchase has no email of its own, so it is not here.

What was sent is on the document, in comments.process: who, when and the subject, never an address.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Dict, List

from django.db import transaction

from apps.core.services.access import EMPLOYEE_ROLES
from apps.core.services.door import Refused

logger = logging.getLogger(__name__)

MODELS = ('invoice', 'order', 'quote')
#: One request sends this many at most, so its answer comes back; the list sends a longer selection in parts.
MOST = 10

#: A document in one of these is not sent: it does not stand, or a person said wait. A blank status, or a word of
#: the company's own, stops nothing.
HELD = {'canceled': 'it was canceled', 'void': 'it no longer stands', 'delete': 'it is marked to be deleted',
        'on-hold': 'a person put it on hold', 'signoff-request': 'it awaits sign-off'}
#: Their email says they were released, so a planned one is released first. An order's goes when it is made.
SENT_WHEN_RELEASED = ('invoice', 'quote')


def held(document, model: str) -> str:
    """Why this document's status keeps its email back, or ''."""
    status = str(document.status or '').strip().lower()
    if status == 'planned' and model in SENT_WHEN_RELEASED:
        return 'it is planned, not released. Release it first'
    return HELD.get(status, '')


def _refuse(ctx, code: str, why: str) -> Refused:
    return Refused(409, code, f'{ctx.model_key.title()} {ctx.obj.ida or ctx.obj.pk} was not emailed: {why}.', {})


def email_document(ctx) -> Dict[str, Any]:
    """Email this document to its contact now. Held or unreleased documents, and one with nobody to send to, are refused."""
    from apps.transactions.services.notify_email import TransactionEmailService as service
    document, model = ctx.obj, ctx.model_key
    why = held(document, model)
    if why:
        raise _refuse(ctx, 'email_held_status', why)
    if not document.contact_id:
        raise _refuse(ctx, 'email_no_contact', 'it names no contact to send it to')
    if not service.contact_addresses(document.contact_id):
        raise _refuse(ctx, 'email_no_address', 'its contact has no email address')
    letter = service.letter(document)
    out: Dict[str, Any] = {'sent': False, 'message': ''}
    # After the commit, as every document email goes: a mail server is not waited for with the document locked.
    transaction.on_commit(lambda: out.update(_send(ctx.actor.user_id, document, letter)))
    return out


def _send(person_id, document, letter) -> Dict[str, Any]:
    from apps.sync.services.connections import ConnectionUnavailable
    from apps.transactions.services import unsent_emails
    from apps.transactions.services.notify_email import MAIL_FAILED
    from apps.transactions.services.notify_email import TransactionEmailService as service
    model, pk = document._meta.model_name, document.pk
    try:
        outcome = service.send(letter)
        sent, message, failed = outcome.sent, outcome.message, outcome.why == 'not_sent'
    except ConnectionUnavailable as e:
        sent, message, failed = False, f'This WebClerk has no mail Connection it can use: {e}', True
    except Exception as e:  # noqa: BLE001 — said to the person; a mail server's words may hold the address
        logger.error('[MAIL] %s %s: not sent, %s', model, pk, type(e).__name__)
        sent, message, failed = False, f'The mail server did not take it ({type(e).__name__}).', True
    if failed:                  # it waits on the person's list, as an automatic one that failed does (Q836)
        unsent_emails.keep(document, MAIL_FAILED, message)
    if not sent:
        return {'sent': False, 'message': message}
    _note(person_id, model, pk, letter.subject)
    if person_id:
        unsent_emails.no_longer_waiting(person_id, model, pk)
    return {'sent': True, 'message': ''}


def _note(person_id, model: str, pk: int, subject: str) -> None:
    from django.apps import apps
    from apps.core.services.comment_stamp import append_comment
    from common import outbound_mail
    Model = apps.get_model('transactions', model)
    text = f'Emailed: {subject}'
    if outbound_mail.mode() != outbound_mail.REAL:
        text += ' (not live data: to the sender\'s own demo address, not the customer)'
    with transaction.atomic():
        document = Model.objects.select_for_update().get(pk=pk)
        append_comment(document, 'process', text, user=person_id, source=f'{model}~email_document',
                       data={'dt': int(time.time() * 1000)})
        Model.objects.filter(pk=pk).update(comments=document.comments)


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
        register_command(model, 'email_document', email_document, roles=EMPLOYEE_ROLES, says=('sent', 'message'))
