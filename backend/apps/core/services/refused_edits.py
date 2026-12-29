"""The log of refused edits of locked records (Bill, Q539: refuse the edit, and log the attempt to a
list to be addressed).

One Log row an attempt, purpose ``refused-edit``: who, the record, the fields they asked to change, and
the answer they were given. Read it at GET /wcapi/log/?purpose=refused-edit. ``door.acts`` calls
``note`` once the refused save, delete or command has rolled back, so the row stands.
"""
from __future__ import annotations

from typing import Any, Mapping

PURPOSE = 'refused-edit'

#: The refusals that say "this record is locked": journalized, settled, locked by hand, or finished.
#: A new lock adds its code here. A version conflict or a missing permission is not one of them.
LOCKED_CODES = frozenset({
    'journalized', 'document_date_journalized', 'receipt_journalized', 'order_journalized', 'invoice_journalized',
    'gl_row_is_posted', 'cash_settled', 'cash_applied', 'document_locked', 'item_locked', 'full_bom_locked',
    'workorder_complete', 'count_recorded', 'delete_refused', 'must_be_reversed', 'receipt_ended', 'invoice_ended',
    'receipts_first', 'cannot_go_back', 'order_has_invoices', 'workorder_undone', 'workorder_ended',
})
#: Keys of a payload that name the record or the request, not a field to change.
_NOT_FIELDS = ('id', 'model_name', 'version')


def note(refused, entry: str, asked: Mapping[str, Any]) -> None:
    """Log this refusal when it is a locked record's. ``entry`` is the door's function and ``asked`` what
    it was called with. The names of the fields asked for are kept, not the values."""
    if refused.code not in LOCKED_CODES:
        return
    from apps.core.models import Log
    payload = asked.get('payload') or {}
    try:
        record_id = int(asked.get('record_id') or payload.get('id'))
    except (TypeError, ValueError):
        record_id = None
    fields = sorted(str(k) for k in payload if k not in _NOT_FIELDS and not str(k).startswith('_'))
    locked = refused.details.get('fields') if isinstance(refused.details, dict) else None
    Log.write_or_queue(PURPOSE, str(asked.get('verb') or entry.removesuffix('_record')),
                       model_name=str(asked.get('model_key') or ''), record_id=record_id, name=refused.message,
                       details={'code': refused.code, 'asked': fields, **({'locked': locked} if locked else {})})
