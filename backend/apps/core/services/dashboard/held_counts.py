"""How many documents are planned, and how many are held out of the GL as no-journal: the two counts every
summary of documents shows (Bill, 2026-12-28, Q823: "I can see value in having some transaction "planned" ...
it is better to have them in the system than on postit notes. We need to report "planned" and "no-journal" counts
in consoles summaries").

One function; the screens show what it answers (components/common/HeldCounts.tsx). A count of zero is
answered too, so a person learns the two words.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List
from urllib.parse import urlencode

from apps.transactions.services.journal_blocks import KINDS, NO_JOURNAL, PLANNED, UNPOSTED, at, tally

#: The documents a summary may be about.
DOCUMENTS = ('quote', 'order', 'invoice', 'purchase', 'receipt', 'workorder', 'requisition', 'cash')
COUNTED = (PLANNED, NO_JOURNAL)
#: The list's own word for what one of these counts counted: /cash?held_count=planned. The server chooses the rows, so a
#: role that sees the count sees its list, though it may not view, or filter on, every field they are chosen by.
LIST_WORD = 'held_count'


def _waiting(rows, kind: str):
    """Of a kind that is journalized, only those the Journalize report has: not posted, and active."""
    return rows.filter(**UNPOSTED) if kind in KINDS else rows


def counted(rows, kind: str, status: str):
    """Those of a queryset that held_counts counts at ``status`` (one of COUNTED)."""
    return at(_waiting(rows, kind), status)


def held_counts(actor, kinds: Iterable[str], narrow: Dict[str, Any] | None = None) -> List[Dict[str, Any]]:
    """[{model, status, count, link}] for each kind and each of the two statuses.

    The rows are those the list shows this person (visible_queryset: company, level, role), narrowed as the
    summary is (``narrow``: {field lookup: value}); ``link`` opens the list of exactly those (LIST_WORD). A kind
    whose rows, or whose status, the person's role does not view is left out, as is a kind that is no document."""
    from apps.core.services.dashboard.dd_card_metrics import _chosen_by, _judge
    from apps.core.services.door import as_actor
    from apps.core.services.record_serialize import visible_queryset
    actor, narrow, out = as_actor(actor), dict(narrow or {}), []
    for kind in kinds:
        if kind not in DOCUMENTS:
            continue
        hidden = _judge(actor, kind)
        if hidden is None or hidden(['status', *_chosen_by(narrow)]):
            continue
        found = tally(_waiting(visible_queryset(kind, actor=actor)[1].filter(**narrow), kind), COUNTED)
        # The list reads a filter from its address only when it carries a lookup.
        asked = {key if '__' in key else f'{key}__exact': ','.join(map(str, value)) if isinstance(value, (list, tuple))
                 else value for key, value in narrow.items()}
        out.extend({'model': kind, 'status': status, 'count': found[status],
                    'link': f'/{kind}?{urlencode({LIST_WORD: status, **asked})}'} for status in COUNTED)
    return out
