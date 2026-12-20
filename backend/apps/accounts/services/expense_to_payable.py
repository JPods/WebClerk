"""A vendor payment posted as an expense and then applied to a bill (Bill, 2026-12-20, Q420 and Q422).

People pay by checkbook, load the expense, then enter the purchase. Applying the payment is accepted and
balanced: the cost is on the expense already and the bill brings it again, so the amount applied moves
from the expense to accounts payable. Taking it off moves the same amount back. The first entry is never
edited. The entry, a note on every record it touches and a line in Alice's log of unusual transactions
are written in the transaction that applies the payment, or none of them is.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal

from django.apps import apps as dj_apps
from django.core.exceptions import ValidationError

CENT = Decimal('0.01')


def _d(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(CENT)


def _standing(cash_id) -> list:
    """The cash's journal rows that no reversal names."""
    GlJournal = dj_apps.get_model('accounts', 'GlJournal')
    rows = list(GlJournal.objects.filter(source_model='cash', source_id=cash_id).order_by('pk'))
    reversed_ids = set(GlJournal.objects.filter(source_model='cash_reversal', source_id=cash_id)
                       .values_list('reversal_of', flat=True))
    return [row for row in rows if row.pk not in reversed_ids]


def _net(rows, account) -> Decimal:
    return sum((_d(r.debit) - _d(r.credit) for r in rows if r.account == account), Decimal('0'))


def posted_expense(cash) -> tuple:
    """(account, amount): the expense the cash posted to and what of it is still there, after what its
    bills took. (None, 0) when it is not posted as an expense."""
    from apps.accounts.services.journalize import expense_postings
    entry = expense_postings([cash.pk]).order_by('pk').first()
    if entry is None:
        return None, Decimal('0')
    return entry.account, _net(_standing(cash.pk), entry.account)


def _plan(cash, receipt, amount: Decimal):
    """(debit account, credit account, amount) of the entry an application of ``amount`` needs, or None
    when the payment is no expense. ValueError, in words for a person, when it cannot be posted."""
    from apps.accounts.services.chart import require_account
    from apps.accounts.services.journalize import _payable_account
    from apps.accounts.services.period_close import is_period_closed

    expense, left = posted_expense(cash)
    if expense is None:
        return None
    try:
        if amount > 0:
            move, payable = min(amount, left), _payable_account(receipt, f'cash {cash.ida}')[0]
            debit, credit = payable, expense
        else:
            Pending = dj_apps.get_model('core', 'Pending')
            from apps.core.models.pending import RECEIPT_CASH_PURPOSE
            events = {str(u) for u in Pending.objects.filter(
                purpose=RECEIPT_CASH_PURPOSE, changes__cash_id=cash.pk, changes__receipt_id=receipt.pk)
                .values_list('uuid', flat=True)}
            moved = [row for row in _standing(cash.pk) if row.event_id in events]
            move = min(-amount, -_net(moved, expense))
            payable = next((row.account for row in moved if row.account != expense), None)
            debit, credit = expense, payable
        if move <= 0:
            return None
        for account in (debit, credit):
            require_account(account, used_by=f'cash {cash.ida}')
    except ValidationError as e:
        raise ValueError(f"cash {cash.ida} is posted as an expense, and the entry that moves it to accounts "
                         f"payable cannot be made: {'; '.join(e.messages)} Nothing was changed.")
    today = datetime.now(timezone.utc)
    if is_period_closed(today.year, today.month):
        raise ValueError(f"cash {cash.ida} is posted as an expense, and the entry that moves it to accounts "
                         f"payable needs an open period: {today:%B %Y} is closed. Reopen it, then try again. "
                         f"Nothing was changed.")
    return debit, credit, move


def check_move(cash, receipt, amount) -> None:
    """Refuse, before anything is written, an application whose entry could not be posted."""
    _plan(cash, receipt, _d(amount))


def move_for_application(pending, cash, receipt) -> None:
    """Post what this application (or its reversal: a negative amount) moves. Called by the applier, in its
    transaction. The Pending's uuid names the entry, so applying twice posts once."""
    from apps.accounts.services.journalize import journal_ida
    GlJournal = dj_apps.get_model('accounts', 'GlJournal')
    event = str(pending.uuid)
    if GlJournal.objects.filter(source_model='cash', source_id=cash.pk, event_id=event).exists():
        return
    amount = _d(pending.changes.get('amount'))
    plan = _plan(cash, receipt, amount)
    if plan is None:
        return
    debit, credit, move = plan
    taken_off = amount < 0
    ida = journal_ida('CJ', cash.ida)
    now = int(datetime.now(timezone.utc).timestamp() * 1000)
    rows = [GlJournal.objects.create(
        ida=ida, account=account, source='automation', type='general', source_id=cash.pk, source_model='cash',
        event_id=event, dt_document=now,                     # the open period, not the payment's own
        note=f"{'Taken off' if taken_off else 'Applied to'} receipt {receipt.ida}"[:255], **side)
        for account, side in ((debit, {'debit': float(move)}), (credit, {'credit': float(move)}))]
    _restage(cash)
    _tell(pending, cash, receipt, move, debit, credit, f"{ida} (rows {', '.join(str(r.pk) for r in rows)})", taken_off)


def _restage(cash) -> None:
    """metadata.gl_accounts shows what the journal holds for the cash."""
    expense, _ = posted_expense(cash)
    rows = _standing(cash.pk)
    bank = next((r.account for r in rows if not r.event_id and r.credit), None)
    totals = defaultdict(Decimal)
    for row in rows:
        totals[row.account] += _d(row.debit) - _d(row.credit)
    purpose = {expense: 'expense', bank: 'cash_disbursement'}
    cash.metadata = {**(cash.metadata or {}), 'gl_accounts': {'event': 'cash-disbursed', 'postings': [
        {'side': 'debit' if net > 0 else 'credit', 'purpose': purpose.get(account, 'accounts_payable'),
         'account': account, 'amount': float(abs(net))} for account, net in totals.items() if net]}}
    type(cash).objects.filter(pk=cash.pk).update(metadata=cash.metadata)


def _tell(pending, cash, receipt, move, debit, credit, entry, taken_off) -> None:
    """The note on the cash, the receipt and its purchase, and Alice's log line."""
    from apps.ai_assistant.services.watch_report import observe
    from apps.core.services.comment_stamp import append_comment
    purchase = receipt.parent if receipt.parent_model == 'purchase' else None
    expense, payable = (debit, credit) if taken_off else (credit, debit)
    by = pending.changes.get('acted_by')
    bill = f"receipt {receipt.ida}{f' of purchase {purchase.ida}' if purchase else ''}"
    text = (f"Payment {cash.ida} was taken off {bill}: ${move} moved back from accounts payable ({payable}) to "
            f"the expense it was posted to ({expense}). GL entry {entry}." if taken_off else
            f"Payment {cash.ida} was already posted as an expense when it was applied to {bill}: ${move} moved "
            f"from the expense ({expense}) to accounts payable ({payable}), so the cost is counted once. "
            f"GL entry {entry}.")
    key = f'expense-to-payable:{pending.pk}'
    for record in filter(None, (cash, receipt, purchase)):
        model = type(record)
        record.comments = model.objects.filter(pk=record.pk).values_list('comments', flat=True).first() or {}
        if append_comment(record, 'process', text, user=by if isinstance(by, int) else None, source='alice',
                          key=key, data={'amount': float(move), 'debit': debit, 'credit': credit,
                                         'cash_id': cash.pk, 'receipt_id': receipt.pk,
                                         'purchase_id': purchase.pk if purchase else None}):
            model.objects.filter(pk=record.pk).update(comments=record.comments)
    observe(category='anomaly', model_name='cash', record_id=cash.pk, message=text, priority=0, dedup_key=key,
            detail='For information; nothing is asked of you.', amount=move,
            links={'cash': [cash.pk], 'receipt': [receipt.pk], **({'purchase': [purchase.pk]} if purchase else {})})
