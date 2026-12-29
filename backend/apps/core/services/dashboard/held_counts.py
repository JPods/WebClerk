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

from apps.transactions.services.journal_blocks import KINDS, NO_JOURNAL, PLANNED, UNPOSTED, tally

#: The documents a summary may be about.
DOCUMENTS = ('quote', 'order', 'invoice', 'purchase', 'receipt', 'workorder', 'requisition', 'cash')
COUNTED = (PLANNED, NO_JOURNAL)


def held_counts(actor, kinds: Iterable[str], narrow: Dict[str, Any] | None = None) -> List[Dict[str, Any]]:
    """[{model, status, count, link}] for each kind and each of the two statuses.

    The rows are those the list shows this person (visible_queryset: company, level, role), narrowed as the
    summary is (``narrow``: {field lookup: value}); ``link`` opens that list. Of a kind that is journalized, only
    those the Journalize report has: not posted, and active (journal_blocks.UNPOSTED). A kind whose rows, or whose
    status, the person's role does not view is left out, as is a kind that is no document."""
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
        chosen = {**narrow, **(UNPOSTED if kind in KINDS else {})}
        found = tally(visible_queryset(kind, actor=actor)[1].filter(**chosen), COUNTED)
        # The list refuses a filter on a field the role does not view (the shipped cash roles lack dt_journaled):
        # the link then leaves it out, and the list may show a posted one more than was counted.
        chosen = {key: value for key, value in chosen.items() if key in narrow or not hidden([key])}
        # The list reads a filter from its address only when it carries a lookup.
        asked = {key if '__' in key else f'{key}__exact': ','.join(map(str, value)) if isinstance(value, (list, tuple))
                 else value for key, value in chosen.items()}
        out.extend({'model': kind, 'status': status, 'count': found[status],
                    'link': f'/{kind}?{urlencode({"status__iexact": status, **asked})}'} for status in COUNTED)
    return out
