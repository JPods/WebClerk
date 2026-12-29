"""Take applied money back off a document (Bill, 2026-12-28, Q787: an Unapply on the cash and the invoice, "yes, with
a reason"; Q810d: "with the normal pending records").

    POST /wcapi/<cash|invoice|receipt>/<id>/applied/    what may be unapplied here; writes nothing
    POST /wcapi/<cash|invoice|receipt>/<id>/unapply/    {"application": n, "reason": "…"}

One application at a time, named by its Pending. The work is ``cash_pending.unapply_cash_application``: a reversing
Pending through the cash door, or, for one still queued, its close. The reason is on that Pending and, by the cash
door, in the process comments of the Cash and of the document. Accounting and admin only.
"""
from __future__ import annotations

from typing import Any, Dict

from apps.core.services.door import Refused


def _here(ctx) -> list:
    """This record's applications that still count and are money: applied with some left, or queued. A discount or a
    write-off is undone by deleting its own Cash (unapply_cash_application says so)."""
    from apps.transactions.services.cash import cash_door
    from apps.transactions.services.cash.cash_pending import ADJUSTMENT_METHODS
    found = (cash_door._applications(cash=ctx.obj) if ctx.model_key == 'cash'
             else cash_door._applications(target=ctx.obj))
    out = []
    for p in found:
        said = p.changes or {}
        if (said.get('kind') or '') in ADJUSTMENT_METHODS:
            continue
        left = cash_door.live(p) if said.get('state') == 'applied' else (
            cash_door._d(said.get('amount')) if said.get('state') == 'pending' else 0)
        if left:
            out.append((p, left))
    return out


def applied(ctx) -> Dict[str, Any]:
    """What is applied here, one row each: the Cash, the invoice or receipt, and the amount still on it."""
    return {'applications': [{
        'application': p.pk, 'cash_id': p.changes.get('cash_id'), 'invoice_id': p.changes.get('invoice_id'),
        'receipt_id': p.changes.get('receipt_id'), 'amount': float(left), 'state': p.changes.get('state'),
        'said': p.changes.get('reason') or ''} for p, left in _here(ctx)]}


def refuse_a_locked_document(ctx, application) -> None:
    """A document locked by hand is unlocked by an admin before money is taken back off it (Bill, 2026-12-28, Q820). An
    unapply asked on the Cash changes the document it paid, so the lock stops it there too, in the same words (audit M5).
    Deleting the Cash does the same, and asks here (CashBehaviour)."""
    from django.apps import apps as dj_apps
    from apps.transactions.services import document_lock
    if 'unapply' in document_lock.COMMANDS_WHILE_LOCKED:
        return
    said = application.changes or {}
    for model, key in (('Invoice', 'invoice_id'), ('Receipt', 'receipt_id')):
        document = dj_apps.get_model('transactions', model).objects.filter(pk=said.get(key) or 0).first()
        if document is not None:
            document_lock.refuse_if_locked(ctx, document)


def unapply(ctx) -> Dict[str, Any]:
    """Take one application back, with the reason: the money returns to its Cash and the document is open again."""
    from apps.transactions.services.cash.cash_door import CashDoorError
    from apps.transactions.services.cash.cash_pending import unapply_cash_application
    name = f'{ctx.model_key} {ctx.obj.pk}'
    reason = str(ctx.data.get('reason') or '').strip()
    if not reason:
        raise Refused(400, 'reason_required', 'Say why this money is taken back: the reason stays on the record.',
                      ctx.model_key)
    found = {p.pk: (p, left) for p, left in _here(ctx)}
    here = {pk: left for pk, (_, left) in found.items()}
    try:
        asked = int(ctx.data.get('application') or 0)
    except (TypeError, ValueError):
        asked = 0
    if asked not in here:
        raise Refused(404 if asked else 400, 'application_not_here',
                      f'Name one application on {name}: {{"application": n, "reason": "…"}}. '
                      + (f'It has: {", ".join(map(str, here))}.' if here else 'It has none to unapply.'),
                      {'applications': list(here)})
    refuse_a_locked_document(ctx, found[asked][0])
    try:
        result = unapply_cash_application(asked, reason, acted_by=ctx.user_id)
    except (ValueError, CashDoorError) as e:
        raise Refused(409, 'not_unapplied', f'Nothing was unapplied: {e}', {'application': asked}) from e
    return {'application': asked, 'state': result['state'], 'unapplied': float(here[asked]),
            'process_note': f'Unapplied {here[asked]:.2f} (application {asked}): {reason}'}


def register() -> None:
    from apps.core.services import access
    from apps.core.services.verbs import PARTY_POSTS, Holds, register_command
    row = Holds('cash', by='cash_id', says=('application', 'state', 'said'), shows={'amount': 'amount'},
                names={'invoice_id': 'invoice', 'receipt_id': 'receipt'})
    for model_key, figure, other in (('cash', 'amount', ()), ('invoice', 'totals.received', ('cash',)),
                                     ('receipt', 'totals.received', ('cash',))):
        register_command(model_key, 'applied', applied, roles=access.ACCOUNTING_ROLES, holds={'applications': row})
        register_command(model_key, 'unapply', unapply, roles=access.ACCOUNTING_ROLES,
                         says=('application', 'state'), shows={'unapplied': figure},
                         writes=other, posts=(*PARTY_POSTS, *(m for m in ('invoice', 'invoice_line') if model_key == 'cash'),
                                              *(m for m in ('receipt',) if model_key != 'receipt'), 'purchase', 'gl_journal', 'alice_observation'))
