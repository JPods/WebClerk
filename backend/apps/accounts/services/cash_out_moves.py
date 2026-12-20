"""Cash paid out that was posted to one place and then applied to another (Bill, 2026-12-20, Q420, Q422).

People pay by checkbook, load the expense, then enter the purchase; or refund a customer and then make the
credit memo. Applying the payment is accepted and balanced. To a receipt: the cost is on the expense
already and the bill brings it again, so the amount applied moves from the expense to accounts payable. To
a customer's credit memo: it moves to accounts receivable, where the credit memo is. Receipts that use
different payable accounts each get their amount on their own. Taking it off moves
the same amount back. The first entry is never edited. The entry, a note on every record it touches and a
line in Alice's log of unusual transactions are written in the transaction that applies the payment, or
none of them is.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal

from django.apps import apps as dj_apps
from django.core.exceptions import ValidationError

CENT = Decimal('0.01')
NAMES = {'payable': 'accounts payable', 'receivable': 'accounts receivable', 'expense': 'the expense'}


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


def posted_to(cash) -> tuple:
    """(account, side, amount): what cash paid out first debited (journalize.cash_out_side's words) and
    what of it is still there, after what its applications moved. (None, None, 0) when not posted."""
    from apps.accounts.services.journalize import account_side
    if not cash.amount or cash.amount > 0:
        return None, None, Decimal('0')
    rows = _standing(cash.pk)
    first = next((r for r in rows if r.debit and not r.event_id), None)
    if first is None:
        return None, None, Decimal('0')
    return first.account, account_side(first.account, cash), _net(rows, first.account)


def posted_expense(cash) -> tuple:
    """(account, amount): the expense the cash posted to and what of it is still there. (None, 0) when it
    is not posted as an expense."""
    account, side, left = posted_to(cash)
    return (account, left) if side == 'expense' else (None, Decimal('0'))


def _is_receipt(doc) -> bool:
    return doc._meta.model_name == 'receipt'


def _applications(cash, doc=None):
    """The applications of this cash, or those of one document."""
    from apps.core.models.pending import CASH_PURPOSE, RECEIPT_CASH_PURPOSE
    found = dj_apps.get_model('core', 'Pending').objects.filter(changes__cash_id=cash.pk)
    if doc is None:
        return found.filter(purpose__in=(CASH_PURPOSE, RECEIPT_CASH_PURPOSE))
    if _is_receipt(doc):
        return found.filter(purpose=RECEIPT_CASH_PURPOSE, changes__receipt_id=doc.pk)
    return found.filter(purpose=CASH_PURPOSE, changes__invoice_id=doc.pk)


def _plan(cash, doc, amount: Decimal, dated_today: bool = True):
    """(debit account, credit account, amount) of the entry an application of ``amount`` needs, or None
    when the payment is on the document's account already. ValueError, in words for a person,
    when it cannot be posted."""
    from apps.accounts.services.chart import require_account
    from apps.accounts.services.journalize import _payable_account, _receivable_account
    from apps.accounts.services.period_close import is_period_closed

    source, side, left = posted_to(cash)
    to = 'payable' if _is_receipt(doc) else 'receivable'
    if source is None:
        return None
    # An application carries its document's sign: a receipt's runs against the cash, an invoice's with it.
    uses = amount if _is_receipt(doc) else -amount
    was = f"cash {cash.ida} is posted to {NAMES[side]} ({source}), and the entry that moves it to {NAMES[to]}"
    try:
        if uses > 0:
            move = min(uses, left)
            debit = _payable_account(doc, f'cash {cash.ida}')[0] if _is_receipt(doc) else _receivable_account(doc.customer_id)
            credit = source
            if debit == source:
                return None
        else:
            events = {str(u) for u in _applications(cash, doc).values_list('uuid', flat=True)}
            moved = [row for row in _standing(cash.pk) if row.event_id in events]
            move = min(-uses, -_net(moved, source))
            debit, credit = source, next((row.account for row in moved if row.account != source), None)
        if move <= 0:
            return None
        for account in (debit, credit):
            require_account(account, used_by=f'cash {cash.ida}')
    except ValidationError as e:
        raise ValueError(f"{was} cannot be made: {'; '.join(e.messages)} Nothing was changed.")
    today = datetime.now(timezone.utc)
    if dated_today and is_period_closed(today.year, today.month):
        raise ValueError(f"{was} needs an open period: {today:%B %Y} is closed. Reopen it, then try again. "
                         f"Nothing was changed.")
    return debit, credit, move


def check_move(cash, doc, amount) -> None:
    """Refuse, before anything is written, an application whose entry could not be posted."""
    _plan(cash, doc, _d(amount))


def _post(cash, doc, event: str, plan, taken_off: bool, **dated) -> list:
    from apps.accounts.services.journalize import journal_ida
    GlJournal = dj_apps.get_model('accounts', 'GlJournal')
    debit, credit, move = plan
    return [GlJournal.objects.create(
        ida=journal_ida('CJ', cash.ida), account=account, source='automation', type='general', source_id=cash.pk,
        source_model='cash', event_id=event, **dated,
        note=f"{'Taken off' if taken_off else 'Applied to'} {doc._meta.model_name} {doc.ida}"[:255], **side)
        for account, side in ((debit, {'debit': float(move)}), (credit, {'credit': float(move)}))]


def move_for_application(pending, cash, doc) -> None:
    """Post what this application (or its reversal) moves. Called by the applier, in its transaction. The
    Pending's uuid names the entry, so applying twice posts once."""
    event, amount = str(pending.uuid), _d(pending.changes.get('amount'))
    if any(row.event_id == event for row in _standing(cash.pk)):
        return
    plan = _plan(cash, doc, amount)
    if plan is None:
        return
    taken_off = (amount if _is_receipt(doc) else -amount) < 0
    rows = _post(cash, doc, event, plan, taken_off,
                 dt_document=int(datetime.now(timezone.utc).timestamp() * 1000))    # the open period
    _restage(cash)
    _tell(pending, cash, doc, plan, rows, taken_off)


def move_for_applied(cash) -> list:
    """The cash has just posted: move what is applied already, dated with its entry. Returns the rows."""
    from apps.core.models.pending import RECEIPT_CASH_PURPOSE
    from apps.transactions.services.cash.cash_door import live
    rows = []
    for pending in _applications(cash).filter(changes__state='applied', changes__reverses__isnull=True).order_by('pk'):
        model, key = (('Receipt', 'receipt_id') if pending.purpose == RECEIPT_CASH_PURPOSE else ('Invoice', 'invoice_id'))
        doc = dj_apps.get_model('transactions', model).objects.filter(pk=pending.changes.get(key)).first()
        plan = doc and live(pending) and _plan(cash, doc, _d(live(pending)), dated_today=False)
        if plan:
            rows += _post(cash, doc, str(pending.uuid), plan, False)
    if rows:
        _restage(cash)
    return rows


def _restage(cash) -> None:
    """metadata.gl_accounts shows what the journal holds for the cash."""
    from apps.accounts.services.journalize import account_side
    rows = _standing(cash.pk)
    bank = next((r.account for r in rows if not r.event_id and r.credit), None)
    totals = defaultdict(Decimal)
    for row in rows:
        totals[row.account] += _d(row.debit) - _d(row.credit)
    purpose = {'payable': 'accounts_payable', 'receivable': 'accounts_receivable', 'expense': 'expense'}
    cash.metadata = {**(cash.metadata or {}), 'gl_accounts': {'event': 'cash-disbursed', 'postings': [
        {'side': 'debit' if net > 0 else 'credit',
         'purpose': 'cash_disbursement' if account == bank else purpose[account_side(account, cash)],
         'account': account, 'amount': float(abs(net))} for account, net in totals.items() if net]}}
    type(cash).objects.filter(pk=cash.pk).update(metadata=cash.metadata)


def _tell(pending, cash, doc, plan, rows, taken_off) -> None:
    """The note on the cash, the document and a receipt's purchase, and Alice's log line."""
    from apps.ai_assistant.services.watch_report import observe
    from apps.core.services.comment_stamp import append_comment
    debit, credit, move = plan
    source, side, _ = posted_to(cash)
    to_side = 'payable' if _is_receipt(doc) else 'receivable'
    to = debit if credit == source else credit
    purchase = doc.parent if _is_receipt(doc) and doc.parent_model == 'purchase' else None
    total = _d((getattr(doc, 'totals', None) or {}).get('total'))
    kind = 'credit memo' if not _is_receipt(doc) and total < 0 else doc._meta.model_name
    name = f"{kind} {doc.ida}{f' of purchase {purchase.ida}' if purchase else ''}"
    entry = f"{rows[0].ida} (rows {', '.join(str(r.pk) for r in rows)})"
    by = pending.changes.get('acted_by')
    was = 'already posted as an expense' if side == 'expense' else f'already posted to {NAMES[side]}'
    if taken_off:
        text = (f"Payment {cash.ida} was taken off {name}: ${move} moved back from {NAMES[to_side]} ({to}) to "
                f"{NAMES[side]} it was posted to ({source}). GL entry {entry}.")
    else:
        text = (f"Payment {cash.ida} was {was} when it was applied to {name}: ${move} moved from {NAMES[side]} "
                f"({source}) to {NAMES[to_side]} ({to})"
                f"{', so the cost is counted once' if side == 'expense' and _is_receipt(doc) else ''}. GL entry {entry}.")
    key = f'expense-to-payable:{pending.pk}' if _is_receipt(doc) else f'cash-out-to-receivable:{pending.pk}'
    links = {'cash': cash, doc._meta.model_name: doc, **({'purchase': purchase} if purchase else {})}
    for record in links.values():
        model = type(record)
        record.comments = model.objects.filter(pk=record.pk).values_list('comments', flat=True).first() or {}
        if append_comment(record, 'process', text, user=by if isinstance(by, int) else None, source='alice', key=key,
                          data={'amount': float(move), 'debit': debit, 'credit': credit,
                                **{f'{name}_id': r.pk for name, r in links.items()}}):
            model.objects.filter(pk=record.pk).update(comments=record.comments)
    observe(category='anomaly', model_name='cash', record_id=cash.pk, message=text, priority=0, dedup_key=key,
            detail='For information; nothing is asked of you.', amount=move,
            links={name: [r.pk] for name, r in links.items()})
