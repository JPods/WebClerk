"""What keeps a document out of the GL: the one list of the statuses that block journalizing.

Bill, Q823 (2026-12-28): "To block journalizing should require a positive prohibition such as
"no-journal". No missing status value should block work flows. We should also report to a user trying to
journalize documents, the number that have a "no-journal" status."

So a document posts unless its status is one of these. A blank status, or a word of the company's own that is
not here, never blocks. Read by the posters (accounts/services/journalize.py), the journalize command, the
preview, the Journalize reports, the period close and GET /wcapi/<model>/fields/; the screens show what those
answer and have no list of their own.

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
#: Written down, not yet done. It is counted, and it blocks nothing.
PLANNED = 'planned'
#: Every kind of document that is journalized.
KINDS = ('invoice', 'cash', 'receipt', 'workorder')
#: The documents of those kinds that posting acts on, as lookups: what the Journalize reports list and what every
#: summary counts. One in the GL already, or not active, waits for nothing.
UNPOSTED = {'dt_journaled': 0, 'is_active': True}

#: What lets a document go: the shipped list of every kind but a workorder has 'released'. Which status a held
#: workorder goes to is asked of Bill (Q832); until then none is named.
_RELEASE = {'workorder': 'change its status'}
#: status -> the kinds it blocks, why, and what to do to post the document ({release}: _RELEASE).
BLOCKS: Dict[str, Dict[str, Any]] = {
    NO_JOURNAL: {'kinds': KINDS, 'why': 'a person holds it out of the GL', 'to_post': '{release}'},
    SIGNOFF_REQUEST: {'kinds': KINDS, 'why': 'it awaits sign-off',
                      'to_post': 'when it is signed off, {release}'},
    # Not a receipt or a workorder, for these three: goods that came in or were used have moved, and it posts them
    # as it did before Q823. Whether it should is asked of Bill (Q834).
    'void': {'kinds': ('invoice', 'cash'), 'why': 'it no longer stands', 'to_post': 'if it does stand, {release}'},
    'delete': {'kinds': ('invoice', 'cash'), 'why': 'it is marked to be deleted',
               'to_post': 'if it is to be kept, {release}'},
    'canceled': {'kinds': ('invoice', 'cash'), 'why': 'it was canceled',
                 'to_post': 'if it does stand, {release}'},
    'on-hold': {'kinds': ('invoice', 'cash'), 'why': 'a person put it on hold',
                'to_post': 'take it off hold: {release}'},
    'consigned': {'kinds': ('invoice',), 'why': 'the goods are consigned, not sold',
                  'to_post': 'when they are sold, {release}'},
    'deferred': {'kinds': ('invoice',), 'why': 'its revenue is not earned before its needed date',
                 'to_post': 'wait for that date, or {release}'},
    'failed': {'kinds': ('cash',), 'why': 'the payment failed, so no money came',
               'to_post': 'if the money did come, {release}'},
}
_NAMES = {'cash': 'cash record'}


def to_post(kind: str, status: str) -> str:
    """What a person does to post a document of this kind that this status holds."""
    return BLOCKS[status]['to_post'].format(release=_RELEASE.get(kind, 'set its status to released'))


def for_kind(kind: str) -> List[Dict[str, str]]:
    """The statuses that block this kind of document, each with why and what to do."""
    return [{'status': status, 'why': block['why'], 'to_post': to_post(kind, status)}
            for status, block in BLOCKS.items() if kind in block['kinds']]


def blocked_by(document, kind: str) -> str:
    """The status that keeps ``document`` out of the GL, or '' when nothing does. A deferred invoice is
    blocked until its needed date."""
    status = str(getattr(document, 'status', '') or '').strip().lower()
    if kind not in BLOCKS.get(status, {}).get('kinds', ()):
        return ''
    if status == 'deferred' and (getattr(document, 'dt_needed', None) or 0) <= int(time.time() * 1000):
        return ''
    return status


def _split(rows, kind: str):
    """(rows with the status as the list spells it, which of them are blocked)."""
    from django.db.models import Q, Value
    from django.db.models.functions import Coalesce, Lower, Trim
    rows = rows.annotate(_word=Lower(Trim(Coalesce('status', Value('')))))
    plain = [b['status'] for b in for_kind(kind) if b['status'] != 'deferred']
    blocked = Q(_word__in=plain)
    if kind in BLOCKS['deferred']['kinds']:
        blocked |= Q(_word='deferred', dt_needed__isnull=False, dt_needed__gt=int(time.time() * 1000))
    return rows, blocked


def held(rows, kind: str, status: str = ''):
    """Those of a queryset that a status keeps out of the GL; only one status's when it is named."""
    rows, blocked = _split(rows, kind)
    rows = rows.filter(blocked)
    return rows.filter(_word=status) if status else rows


def postable(rows, kind: str):
    """Those of a queryset that no status keeps out of the GL."""
    rows, blocked = _split(rows, kind)
    return rows.exclude(pk__in=rows.filter(blocked).values('pk'))


def tally(rows, statuses) -> Dict[str, int]:
    """{status: how many of a queryset have it}, zero included, however the record spells it."""
    from django.db.models import Count, Value
    from django.db.models.functions import Coalesce, Lower, Trim
    found = dict(rows.order_by().annotate(_word=Lower(Trim(Coalesce('status', Value(''))))).filter(_word__in=statuses)
                 .values('_word').annotate(n=Count('pk')).values_list('_word', 'n'))
    return {status: found.get(status, 0) for status in statuses}


def counts(rows, kind: str) -> List[Dict[str, Any]]:
    """How many of a queryset each blocking status keeps out of the GL, no-journal first:
    [{status, count, why, to_post, message}]. A status that holds none is left out, except no-journal,
    which says zero, so a person learns the word."""
    blocks = for_kind(kind)
    found = tally(held(rows, kind), [block['status'] for block in blocks])
    return [{**block, 'count': found[block['status']], 'message': said(kind, block['status'], found[block['status']])}
            for block in blocks if found[block['status']] or block['status'] == NO_JOURNAL]


def said(kind: str, status: str, count: int) -> str:
    """The count of one blocking status in words, with what to do about it."""
    name = _NAMES.get(kind, kind)
    if not count:
        return f"No {name} has status '{status}' ({BLOCKS[status]['why']})."
    who = f'1 {name} is' if count == 1 else f'{count} {name}s are'
    return (f"{who} not posted, status '{status}': {BLOCKS[status]['why']}. "
            f"To post {'it' if count == 1 else 'one'}, {to_post(kind, status)}, then journalize.")


def coaching(document, kind: str) -> str:
    """Why this one document does not post and what to change; '' when no status blocks it."""
    status = blocked_by(document, kind)
    if not status:
        return ''
    name = f'{_NAMES.get(kind, kind).capitalize()} {document.ida or document.pk}'
    return (f"{name} was not posted. Its status is '{status}': {BLOCKS[status]['why']}. "
            f"To post it, {to_post(kind, status)}, then journalize.")
