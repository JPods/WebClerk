"""What keeps a document out of the GL: the one list of the statuses that block journalizing.

Bill, Q823 (2026-12-28): "To block journalizing should require a positive prohibition such as
"no-journal". No missing status value should block work flows. We should also report to a user trying to
journalize documents, the number that have a "no-journal" status."

So a document posts unless its status is one of these. A blank status, or a word of the company's own that is
not here, never blocks. Read by the posters (accounts/services/journalize.py), the journalize command, the
preview, the Journalize reports, the period close and GET /wcapi/<model>/fields/; the screens show what those
answer and have no list of their own.

A document locked by hand is held too, whatever its status says: the lock is asked of document_lock, as the door
asks it, and an admin unlocks it first.

``no-journal`` holds the document out of the GL and changes nothing else: the customer still owes, the stock
still moved, the balance and the aging still count it.

``planned`` is not here: posting a planned document releases it in the same act (Bill, Q826, as on 2026-11-08;
validate_status.RELEASES_ON_POST). How many are planned is told beside these counts (validate_status.planned_in).
"""
from __future__ import annotations

import time
from typing import Any, Dict, List

#: A person holds this document out of the GL (goods consigned, not sold, was WebClerk2's case).
NO_JOURNAL = 'no-journal'
#: A person has said wait: it is not posted until it is signed off (Bill, Q827).
SIGNOFF_REQUEST = 'signoff-request'
#: A person locked the document by hand. The lock itself says so (document_lock.lock_of), not the word in status.
LOCKED = 'locked'
#: Written down, not yet done. It is counted, and it blocks nothing.
PLANNED = 'planned'
#: Every kind of document that is journalized.
KINDS = ('invoice', 'cash', 'receipt', 'workorder')
#: The documents of those kinds that posting acts on, as lookups: what the Journalize reports list and what every
#: summary counts. One in the GL already, or not active, waits for nothing.
UNPOSTED = {'dt_journaled': 0, 'is_active': True}

#: What lets a document go. 'released' is on the shipped list of every one of these kinds (Bill, Q832).
_RELEASE = 'set its status to released'
#: status -> the kinds it blocks, why, and what to do to post the document ({release}: _RELEASE).
BLOCKS: Dict[str, Dict[str, Any]] = {
    NO_JOURNAL: {'kinds': KINDS, 'why': 'a person holds it out of the GL', 'to_post': '{release}'},
    SIGNOFF_REQUEST: {'kinds': KINDS, 'why': 'it awaits sign-off',
                      'to_post': 'when it is signed off, {release}'},
    LOCKED: {'kinds': ('invoice', 'receipt'), 'why': 'a person locked it by hand',
             'to_post': 'unlock it first (an admin or superuser can)'},
    # A document is held by every status that negates it (_ENDED), not by one that says it finished.
    'void': {'kinds': ('invoice', 'cash'), 'why': 'it no longer stands', 'to_post': 'if it does stand, {release}'},
    'delete': {'kinds': ('invoice', 'cash'), 'why': 'it is marked to be deleted',
               'to_post': 'if it is to be kept, {release}'},
    'canceled': {'kinds': ('invoice', 'cash'), 'why': 'it was canceled',
                 'to_post': 'if it does stand, {release}'},
    # A hold is a hold for every kind (Bill, Q873: "yes, on-hold and no-journal").
    'on-hold': {'kinds': KINDS, 'why': 'a person put it on hold',
                'to_post': 'take it off hold: {release}'},
    'consigned': {'kinds': ('invoice',), 'why': 'the goods are consigned, not sold',
                  'to_post': 'when they are sold, {release}'},
    'deferred': {'kinds': ('invoice',), 'why': 'its revenue is not earned before its needed date',
                 'to_post': 'wait for that date, or {release}'},
    'failed': {'kinds': ('cash',), 'why': 'the payment failed, so no money came',
               'to_post': 'if the money did come, {release}'},
}
#: What one that has ended says, at any word of validate_status.NEGATING: it gave back what it did (ended.py), so there is nothing to
#: post (Q834, Q849). 'void', 'delete' and 'canceled' of an invoice and a payment say why in BLOCKS.
_ENDED = {'receipt': {'why': 'this receipt has ended',
                      'to_post': 'make a new receipt; or, if its goods did come in on this one, {release}'},
          'workorder': {'why': 'this workorder has ended', 'to_post': 'make a new workorder; or, if its work was never undone, {release}'},
          'invoice': {'why': 'this invoice has ended', 'to_post': 'if it does stand, {release}'},
          'cash': {'why': 'this payment has ended', 'to_post': 'if the money did come, {release}'}}
_NAMES = {'cash': 'cash record'}


def _ended(kind: str) -> frozenset:
    from apps.transactions.services.validate_status import NEGATING      # it reads this module
    return NEGATING if kind in _ENDED else frozenset()


def _block(kind: str, status: str) -> Dict[str, Any]:
    """The block this status is for this kind, or {}."""
    block = BLOCKS.get(status, {})
    if kind in block.get('kinds', ()):
        return block
    return _ENDED[kind] if status in _ended(kind) else {}


def to_post(kind: str, status: str) -> str:
    """What a person does to post a document of this kind that this status holds."""
    return _block(kind, status)['to_post'].format(release=_RELEASE)


def for_kind(kind: str) -> List[Dict[str, str]]:
    """The statuses that block this kind of document, each with why and what to do."""
    return [{'status': status, 'why': _block(kind, status)['why'], 'to_post': to_post(kind, status)}
            for status in dict.fromkeys((*BLOCKS, *sorted(_ended(kind)))) if _block(kind, status)]


def blocked_by(document, kind: str) -> str:
    """What keeps ``document`` out of the GL, as BLOCKS names it, or '' when nothing does: its lock, else its
    status. A deferred invoice is blocked until its needed date."""
    from apps.transactions.services.document_lock import lock_of
    if kind in BLOCKS[LOCKED]['kinds'] and lock_of(document):
        return LOCKED
    status = str(getattr(document, 'status', '') or '').strip().lower()
    if status == LOCKED or not _block(kind, status):
        return ''
    if status == 'deferred' and (getattr(document, 'dt_needed', None) or 0) <= int(time.time() * 1000):
        return ''
    return status


def _worded(rows):
    """The rows, each with its status as the lists spell it, as ``_word``."""
    from django.db.models import Value
    from django.db.models.functions import Coalesce, Lower, Trim
    return rows.annotate(_word=Lower(Trim(Coalesce('status', Value('')))))


def _split(rows, kind: str):
    """The rows, each with what blocks it as ``_held``, or '': blocked_by, asked of the database."""
    from django.db.models import Case, CharField, F, Q, Value, When
    from apps.transactions.services.document_lock import locked_rows
    statuses = [b['status'] for b in for_kind(kind) if b['status'] not in (LOCKED, 'deferred')]
    cases = [When(_word__in=statuses, then=F('_word'))]
    if kind in BLOCKS[LOCKED]['kinds']:
        cases.insert(0, When(locked_rows(), then=Value(LOCKED)))
    if kind in BLOCKS['deferred']['kinds']:
        cases.append(When(Q(_word='deferred', dt_needed__gt=int(time.time() * 1000)), then=Value('deferred')))
    return _worded(rows).annotate(_held=Case(*cases, default=Value(''), output_field=CharField()))


def held(rows, kind: str, block: str = ''):
    """Those of a queryset that something keeps out of the GL; only one block's when it is named."""
    rows = _split(rows, kind)
    return rows.filter(_held=block) if block else rows.exclude(_held='')


def postable(rows, kind: str):
    """Those of a queryset that nothing keeps out of the GL."""
    return _split(rows, kind).filter(_held='')


def tally(rows, statuses) -> Dict[str, int]:
    """{status: how many of a queryset have it}, zero included, however the record spells it."""
    from django.db.models import Count
    found = dict(_worded(rows.order_by()).filter(_word__in=statuses)
                 .values('_word').annotate(n=Count('pk')).values_list('_word', 'n'))
    return {status: found.get(status, 0) for status in statuses}


def at(rows, status: str):
    """Those of a queryset that tally counts at this status."""
    return _worded(rows).filter(_word=status)


def counts(rows, kind: str) -> List[Dict[str, Any]]:
    """How many of a queryset each block (its lock, a status) keeps out of the GL, no-journal first:
    [{status, count, why, to_post, message}]. One that holds none is left out, except no-journal,
    which says zero, so a person learns the word."""
    from django.db.models import Count
    found = dict(held(rows, kind).order_by().values('_held').annotate(n=Count('pk')).values_list('_held', 'n'))
    return [{**block, 'count': found.get(block['status'], 0),
             'message': said(kind, block['status'], found.get(block['status'], 0))}
            for block in for_kind(kind) if found.get(block['status']) or block['status'] == NO_JOURNAL]


def said(kind: str, status: str, count: int) -> str:
    """The count of one blocking status in words, with what to do about it."""
    name = _NAMES.get(kind, kind)
    if not count:
        return f"No {name} has status '{status}' ({_block(kind, status)['why']})."
    who = f'1 {name} is' if count == 1 else f'{count} {name}s are'
    because = LOCKED if status == LOCKED else f"status '{status}'"
    # The reasons are written of one document ("a person holds it out of the GL"), so of several they are said of each.
    why = _block(kind, status)['why']
    return (f"{who} not posted, {because}{': ' if count == 1 else ', each because '}{why}. "
            f"To post {'it' if count == 1 else 'one'}, {to_post(kind, status)}, then journalize.")


def coaching(document, kind: str) -> str:
    """Why this one document does not post and what to change; '' when nothing blocks it."""
    status = blocked_by(document, kind)
    if not status:
        return ''
    name = f'{_NAMES.get(kind, kind).capitalize()} {document.ida or document.pk}'
    because = 'It is locked' if status == LOCKED else f"Its status is '{status}'"
    return (f"{name} was not posted. {because}: {_block(kind, status)['why']}. "
            f"To post it, {to_post(kind, status)}, then journalize.")
