"""What a journalized document locks: the one list. The models' guards refuse a change to it
(base_transaction_model, base_line_model), GET /wcapi/<model>/fields/?id= reports it, and a screen
asks that endpoint; none has a list of its own.

Bill, 2026-09-17: its total and the values that make it up are locked. Q567, 2026-12-24: no changes
are allowed to posted (journaled) invoices: so whose document it is and its terms, which its entry
and its ledger rows were posted from, are locked with them. Cash and operational work are not:
applying a payment, adding a comment or moving an operational field stays open.
"""
from __future__ import annotations

from typing import Any, Dict, List

#: The values that make up a total, on a document and on its lines.
LINE = ('quantity', 'price', 'cost', 'tax', 'commission')
DOCUMENT = ('totals', *LINE, 'customer', 'vendor', 'terms')

#: What moves on a posted document without changing what it posted. In totals, cash: a payable's paid
#: and an invoice's write-off are cash, not content (without them a write-off on a journalized invoice
#: raised JournalizedLockError, which the applier swallowed into the queue — money that looked applied
#: and never was; Fable, 2026-09-22). In commission, the mark that it is in the GL.
OPEN_KEYS = {'totals': ('received', 'balance', 'cash_state', 'paid', 'adjusted'),
             'commission': ('accrued', 'dt_accrued')}


def locked_on(model, names) -> List[str]:
    """Those of ``names`` this model has."""
    held = {f.name for f in model._meta.concrete_fields}
    return [name for name in names if name in held]


def columns(model, names) -> List[str]:
    """The columns the names are stored in (customer is customer_id)."""
    return [model._meta.get_field(name).attname for name in names]


def _figures(value: Any, skip=(), path: str = '') -> Dict[str, Any]:
    """{path: value} of what a value holds: numbers rounded, and nothing for a blank or a zero, so an
    envelope that only gained its empty keys has not changed."""
    if isinstance(value, dict):
        return {k: v for key, held in value.items() if key not in skip
                for k, v in _figures(held, path=f'{path}.{key}' if path else str(key)).items()}
    if isinstance(value, (list, tuple)):
        return {k: v for i, held in enumerate(value) for k, v in _figures(held, path=f'{path}.{i}').items()}
    if value in (None, '', False):
        return {}
    try:
        number = round(float(value), 6)
    except (TypeError, ValueError):
        return {path: str(value)}
    return {path: number} if number else {}


def changed(stored: Dict[str, Any], record, names) -> List[str]:
    """The paths of these columns whose value on ``record`` is not the stored one."""
    out = []
    for name in names:
        was, now = (_figures(v, OPEN_KEYS.get(name, ())) for v in (stored.get(name), getattr(record, name, None)))
        out += [f'{name}.{path}' if path else name.removesuffix('_id')
                for path in set(was) | set(now) if was.get(path) != now.get(path)]
    return sorted(out)
