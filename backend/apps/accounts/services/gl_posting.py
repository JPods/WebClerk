"""The one place a row reaches the general ledger: a whole entry at a time, balanced or not at all.

A card surcharge was posted as cash 103 against receivables 103 and income 3, and journalize answered success (audit
L2c-001, 2026-12-28). Each poster checked its own balance or did not. Now none writes a row itself: it hands its entry
here, and an entry whose debits and credits differ is refused before a row is written, whoever sends it.
"""
from __future__ import annotations

import functools
from decimal import Decimal

from django.apps import apps as dj_apps
from django.db import transaction


class Unbalanced(ValueError):
    """An entry whose debits and credits differ. Nothing of it was written."""


def _side(rows, side: str) -> Decimal:
    total = Decimal('0')
    for row in rows:
        total += Decimal(str((row.get(side) if isinstance(row, dict) else getattr(row, side)) or 0))
    return total.quantize(Decimal('0.01'))


def post(rows: list, *, mends=()) -> list:
    """Write one entry: ``rows`` are the GlJournal fields of its rows, in order. Returns them as saved.

    ``mends``: rows already in the journal that this entry takes back or completes (a reversal, a forced balance). They
    and the new rows must balance together, so an older entry that is out of balance can still be corrected."""
    rows, mends = list(rows), list(mends)
    debits, credits = _side(rows + mends, 'debit'), _side(rows + mends, 'credit')
    if debits != credits:
        raise Unbalanced(f'Out of balance: debits {debits} credits {credits}. Nothing was posted.')
    GlJournal = dj_apps.get_model('accounts', 'GlJournal')
    with transaction.atomic():
        return [GlJournal.objects.create(**row) for row in rows]


def answers_unbalanced(source_model: str):
    """A document's poster answers an unbalanced entry as it answers any other exception, its writes rolled back."""
    def wrap(poster):
        @functools.wraps(poster)
        def run(source_id, *args, **kwargs):
            try:
                with transaction.atomic():
                    return poster(source_id, *args, **kwargs)
            except Unbalanced as e:
                return {'created': 0, 'status': 'exception', 'error': str(e), 'source_id': source_id,
                        'source_model': source_model, 'postings': []}
        return run
    return wrap
