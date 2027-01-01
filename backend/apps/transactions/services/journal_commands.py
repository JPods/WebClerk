"""Unjournalize: a command on the record, kept and made glaring (Bill, 2026-09-26).

"We will force the users to make amending documents … Users will frequently unjournalize
records, correct things, then rerun journals. My preference is they do not. They should find the
defects [and] create an adjustment document so the fault becomes glaring, and hopefully later
preventable." And: "Keep the capacity to unjournalize."

So a journalized record refuses change and coaches toward an amending document
(transactions/behaviours.refuse_if_journalized), and unjournalizing stays possible:
``POST /wcapi/<model>/<id>/unjournalize/ {"reason": "..."}``. It reverses the record's GL postings,
an invoice's commission with them (mirror entries; nothing is erased), clears the journal lock, and stamps who and why in the
record's ``comments.process`` with source ``unjournalize`` — the entry Alice's weekly scrub counts
as a fault signal. Frequent use is the defect to find.
~/Allie/readmes/assessments/2026-09-24-one-route-per-verb.md §16d
"""
from __future__ import annotations

import logging
from typing import Any, Dict

from apps.core.services.door import Refused

logger = logging.getLogger(__name__)

#: every journalizable header (validate_status.JOURNALIZABLE_MODELS, headers only)
UNJOURNALIZE_MODELS = ('invoice', 'cash', 'purchase', 'receipt', 'workorder')


def unjournalize(ctx) -> Dict[str, Any]:
    from apps.accounts.services.ledger_balance import reverse_gl_entries
    from apps.core.services.comment_stamp import append_comment
    from apps.transactions.services.validate_status import is_journalized

    obj = ctx.obj
    reason = str((ctx.data or {}).get('reason') or '').strip()
    if not reason:
        raise Refused(400, 'reason_required',
                      'Say why this must be unjournalized; an amending document is the usual way '
                      '(a return line, an adjustment invoice, a count workorder).', ctx.model_key)
    if ctx.model_key == 'receipt':
        from apps.accounts.services.small_sting import sting_rejected
        if sting_rejected(obj):
            raise Refused(409, 'sting_rejected', sting_rejected(obj), obj.pk)
    if not is_journalized(obj):
        raise Refused(409, 'not_journalized', f'{ctx.model_key} {obj.pk} is not journalized.', obj.pk)

    # The GL first: a reversal re-reads the record's comments, so its own note is written after.
    reversed_count = reverse_gl_entries(obj, reason=reason)
    fields = ['dt_journaled', 'comments', 'dt_modified', 'version']
    if ctx.model_key == 'invoice':
        from apps.transactions.services.pricing.commission_compute import reverse_commission
        reversed_count += reverse_commission(obj, reason)
        fields.append('commission')
    user = getattr(ctx.actor, 'user', None)
    append_comment(obj, 'process', f'Unjournalized: {reason}', user=user, source='unjournalize')
    obj.dt_journaled = 0
    obj.save(update_fields=fields)
    _clear_movement_marks(obj)
    logger.warning('[unjournalize] %s %s by %s: %s (%d GL rows reversed)', ctx.model_key, obj.pk,
                   getattr(user, 'pk', ctx.actor.kind), reason, reversed_count)
    return {'id': obj.pk, 'reversed': reversed_count, 'reason': reason}


def _clear_movement_marks(obj) -> None:
    """The inventory movements a document posted are unposted with it (their GL rows were just
    reversed), so journalizing it again posts them again."""
    from django.db.models import Q
    from apps.products.models.inventory_layer import InventoryMovement
    lines = getattr(obj, 'lines', None)
    if lines is None:
        return
    # A movement names the line that caused it; an opening's name the workorder itself
    # (restate_gl_by_layer), and journalize_workorder posts both.
    InventoryMovement.objects.filter(
        Q(parent_model=lines.model._meta.model_name, parent_id__in=lines.values('pk'))
        | Q(parent_model=obj._meta.model_name, parent_id=obj.pk)).update(dt_journaled=0)


def journalize(ctx) -> Dict[str, Any]:
    """POST /wcapi/<invoice|cash|receipt|workorder>/<id>/journalize/ (Bill, 2026-09-28/30): a
    received receipt posts its payable and its layers' value; a workorder posts its unposted
    events; an invoice and a cash post their entries (2026-10-27: the flight simulator posts each
    document through this one door, after its journal_preview)."""
    from apps.accounts.services import journalize as posting
    from apps.transactions.services import journal_blocks, validate_status
    held = '' if ctx.obj.dt_journaled else journal_blocks.blocked_by(ctx.obj, ctx.model_key)
    if held:      # the only statuses that refuse; a blank one never does (Q823)
        raise Refused(409, 'journal_held', journal_blocks.coaching(ctx.obj, ctx.model_key), {'status': held})
    missing = validate_status.incomplete(ctx.obj, ctx.model_key)
    if missing:   # a money step: the document is complete or it stays as it is (the team, 2026-11-06)
        raise Refused(409, 'incomplete_document',
                      validate_status.incomplete_coaching(ctx.model_key, 'journalize', missing),
                      {'missing': missing})
    released_here = ''
    # A coached post, not a barrier (Bill, 2026-11-08): a document that is not released yet, a planned
    # one among them (Q826), releases in the same act as its post, through the save door as the person (its
    # release gate and hooks run), and the answer names both acts.
    if validate_status.releases_on_post(ctx.obj, ctx.model_key):
        from apps.core.services.save import save_record
        was = ctx.obj.status
        save_record(ctx.actor, {'id': ctx.obj.pk, 'status': 'released'}, model_key=ctx.model_key)
        ctx.obj.refresh_from_db()
        released_here = f"{ctx.obj.ida or ctx.obj.pk} was {was or 'without a status'}: released and posted."
    post = {'invoice': posting.journalize_invoice, 'cash': posting.journalize_cash,
            'receipt': posting.journalize_receipt,
            'workorder': posting.journalize_workorder}[ctx.model_key]
    if ctx.model_key == 'receipt':
        # A charge no line carries posts to its own account, and the person says so first (Bill,
        # 2026-11-25: "warn users that they have unallocated costs before journalizing. Make them
        # check a checkbox to force journaling").
        result = post(ctx.obj.pk, post_unallocated=bool((ctx.data or {}).get('post_unallocated')))
        if result.get('error') == 'Unallocated charges':
            owed = ', '.join(f'{comp} {amount:,.2f}' for comp, amount in result['unallocated'].items())
            raise Refused(409, 'unallocated_charges',
                          f'This receipt has charges no line carries: {owed}. Run spread on the receipt '
                          f'or type each line\'s share to put them into inventory. To post them as they '
                          f'are, to the unallocated-receipt account, confirm with "post_unallocated": true.',
                          {'unallocated': result['unallocated']})
    else:
        result = post(ctx.obj.pk)
    if result.get('error'):
        error = result['error']
        code = ('card_not_charged' if result.get('status') == 'skipped_payservice' else
                'already_journalized' if error == 'Already journalized' else
                'nothing_received' if error.startswith('Nothing received') else
                'nothing_to_journalize' if error.startswith('Nothing to journalize') else 'journalize_failed')
        raise Refused(400 if code == 'journalize_failed' else 409, code, error, ctx.obj.pk)
    from apps.accounts.services.missing_cost import sees_cost, warning
    unanswered = result.pop('missing_cost', None)
    _log_journalized(ctx, result, warning(unanswered, figures=False))
    if unanswered:      # posted as ever: whoever asked is told, and so is the log when nobody was there (Q931)
        result['warning'] = warning(unanswered, figures=sees_cost(ctx.actor))
        logger.warning('[journalize] %s', warning(unanswered, figures=False))
    posted_apart = [f'unallocated {comp} {amount:,.2f} posted to the unallocated-receipt account, not to inventory.'
                    for comp, amount in (result.get('unallocated') or {}).items()]
    result['messages'] = (([released_here] if released_here else []) + posted_apart
                          + list(result.get('messages') or []))
    return result


def _log_journalized(ctx, result: Dict[str, Any], warned: str = '') -> None:
    """The document says who journalized it and when, in comments.process beside its
    unjournalize entries (Bill, 2026-11-26: "All journals should be logged in the journal and the
    originating record"). Each GL row says the same of itself (GlJournal._log_posted). Unallocated
    charges posted on the person's confirmation are named, so the checkbox has a name and a time
    behind it. ``warned`` is a cost that was not posted, without its amount: a comment is read by people
    who may not see cost. The poster wrote the journal lock with an update, so this does too."""
    import time
    from apps.core.services.comment_stamp import append_comment
    obj = ctx.obj
    model = type(obj)
    held = model.objects.filter(pk=obj.pk).values_list('comments', flat=True).first()
    obj.comments = held if isinstance(held, dict) else {}
    unallocated = result.get('unallocated') or {}
    text = f"Journalized: {result.get('created', 0)} GL rows."
    data: Dict[str, Any] = {'dt': int(time.time() * 1000), 'created': result.get('created', 0)}
    if unallocated:
        owed = ', '.join(f'{comp} {amount:,.2f}' for comp, amount in unallocated.items())
        text += f' Unallocated charges posted on confirmation: {owed}.'
        data.update(post_unallocated=True, unallocated=unallocated)
    if warned:
        text += f' {warned}'
        data['missing_cost'] = True
    append_comment(obj, 'process', text, user=getattr(ctx.actor, 'user', None),
                   source='journalize', data=data)
    model.objects.filter(pk=obj.pk).update(comments=obj.comments)


def force_balance(ctx) -> Dict[str, Any]:
    """POST /wcapi/<model>/<id>/force_balance/ {"user_statement": "...", "adjustment_account": ""}: an
    adjusting row that balances the record's journal entry. The record says who did it, from the login
    and never from the request, why, and what was added, in comments.process beside its other journal acts."""
    from apps.accounts.services.chart import UndefinedAccountError
    from apps.accounts.services.journalize import force_to_balance
    from apps.core.services.comment_stamp import append_comment
    obj, data = ctx.obj, ctx.data or {}
    statement = str(data.get('user_statement') or '').strip()
    if len(statement) < 10:
        raise Refused(400, 'reason_required', 'Say why the entry is forced to balance, in at least 10 characters: '
                      '"user_statement" is kept on the entry and the record.', ctx.model_key)
    try:
        added = force_to_balance(obj, statement, str(data.get('adjustment_account') or ''))
    except ValueError as e:
        raise Refused(409, 'nothing_to_force', f'{ctx.model_key} {obj.ida or obj.pk}: {e}.', obj.pk)
    except UndefinedAccountError as e:
        raise Refused(400, 'account_unknown', '; '.join(e.messages), ctx.model_key)
    obj.refresh_from_db(fields=['comments'])        # an entry dated in the next period noted it there
    append_comment(obj, 'process', f"Forced to balance: {added['side']} {added['amount']:,.2f} on {added['account']}. "
                   f"{statement}", user=getattr(ctx.actor, 'user', None), source='force_balance', data=added)
    obj.save(update_fields=['comments', 'dt_modified', 'version'])
    return added


def register() -> None:
    from apps.core.services import access
    from apps.core.services.verbs import PARTY_POSTS, Holds, register_command
    # Q553 (Bill): journalize on a single record stays with accounting and admin. An editable
    # field on the document opened both commands to a rep, an agent and sales (review change 3).
    for model_key in UNJOURNALIZE_MODELS:
        register_command(model_key, 'unjournalize', unjournalize, roles=access.ACCOUNTING_ROLES,
                         says=('reversed', 'reason'), posts=('gl_journal', 'products.inventorymovement', *PARTY_POSTS))
        register_command(model_key, 'force_balance', force_balance, roles=access.ACCOUNTING_ROLES,
                         says=('account', 'amount', 'side', 'residual'), posts=('gl_journal', *PARTY_POSTS))
    posted = Holds('gl_journal', needed=True, shows={'rep': 'account'})
    moved = Holds('invoice', by='invoice_id',
                  shows={'currency': 'finance.exchange_currency', 'captured_rate': 'finance.exchange_rate',
                         'current_rate': 'finance.exchange_rate', 'amount': 'totals.total'})
    # The charges no line carries, by kind: each is the receipt's own leaf of that name.
    unallocated = Holds('receipt', shows={
        kind: f'totals.unallocated.{kind}' for kind in ('duty', 'freight', 'handling', 'vat')})
    answers = {
        'invoice': dict(says=('created', 'invoice_ida', 'messages', 'warning'), shows={'commission_accrued': 'commission.total'},
                        holds={'postings': posted}),
        'cash': dict(says=('created', 'cash_ida', 'messages', 'status', 'message'),
                     holds={'postings': posted,
                            'fx': Holds('cash', shows={'amount': 'metadata.fx.amount', 'direction': 'metadata.fx.direction'},
                                        holds={'invoices': moved})}),
        'receipt': dict(says=('created', 'receipt_ida', 'messages'),
                        shows={'inventory': 'totals.total', 'payable': 'totals.total',
                               'received_not_billed': 'totals.total'},
                        holds={'unallocated': unallocated},
                        # The refusal that asks the person to confirm lists the same charges: the
                        # screen opens its "post unallocated" dialog from them (WorkflowSelect).
                        refused=Holds('receipt', holds={'unallocated': unallocated})),
        'workorder': dict(says=('created', 'workorder_ida', 'events', 'messages', 'status')),
    }
    for model_key, answer in answers.items():
        register_command(model_key, 'journalize', journalize, roles=access.ACCOUNTING_ROLES,
                         posts=('gl_journal', 'products.inventorymovement', 'accounts.erosion', *PARTY_POSTS), **answer)
