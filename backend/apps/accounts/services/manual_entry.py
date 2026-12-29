"""A manual journal entry: an adjusting entry a person makes (Bill, 2026-12-28, Q788: "Yes, balanced + reversal").

    POST /wcapi/gl_account/<id>/journal_entry/   {"memo": "…", "lines": [{"account": code, "debit": x} | {…, "credit": x}, …]}
    POST /wcapi/gl_journal/<id>/reverse_entry/   {"reason": "…"}      any row of the entry

Debits equal credits or nothing is posted, every account is in the chart and active, none is receivables or payables
(_refuse_control_accounts), and there is a memo. An entry on an inventory account is allowed (Bill, Q844: "yes"): its rows and
the answer say it is a manual inventory value entry, and the balance check lists it while it stands, for the account then
differs from the value of the stock. It is posted
by journalize (journalize_manual) and never edited or deleted: the save door refuses that for every GL row
(accounts/behaviours.py). It is corrected by its exact opposite, each row naming the row it takes back (reversal_of),
written where every reversal is (ledger_balance.reverse_gl_rows). The entry is started from an account of the chart,
because a command is run on a record; that account need not be one of its lines. Accounting and admin only.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, Dict

from apps.core.services.door import Refused


def _figure(value, name: str, n: int) -> Decimal:
    if value in (None, ''):
        return Decimal('0')
    try:
        figure = Decimal(str(value))
        if isinstance(value, bool) or not figure.is_finite() or figure < 0 or figure != figure.quantize(Decimal('0.01')):
            raise InvalidOperation
    except InvalidOperation:
        raise Refused(400, 'amount_invalid',
                      f'Line {n}: {name} is an amount above zero with at most two decimals, not {value}. Nothing was posted.',
                      {'line': n}) from None
    return figure


def _control_accounts() -> dict:
    """{account: (what its balance must equal, what to correct instead)} of the accounts whose detail is kept elsewhere."""
    from apps.accounts.services.chart import role_account
    from apps.accounts.services.journalize import PAYABLE_ROLES
    from apps.orgs.models import OrgBase
    receivable = {role_account('accounts_receivable', required=False),
                  *OrgBase.objects.exclude(gl_accounts__ar=None).values_list('gl_accounts__ar', flat=True)}
    payable = {role_account(role, required=False) for role in PAYABLE_ROLES}
    return {account: said for accounts, said in (
        (receivable, ("what the customers' ledgers say", 'the invoice or the payment (a credit memo, an adjustment)')),
        (payable, ("what the vendors' ledgers say", 'the receipt or the payment')),
    ) for account in accounts if account}


def _refuse_control_accounts(postings) -> None:
    """No typed entry on receivables or payables: it would set the account apart from its detail, and nothing would notice
    (review of Q788, 2026-12-28)."""
    control = _control_accounts()
    for n, posting in enumerate(postings, 1):
        if posting['account'] in control:
            equals, instead = control[posting['account']]
            raise Refused(409, 'control_account',
                          f"Line {n}: the balance of {posting['account']} must equal {equals}, and an entry typed here would "
                          f'set them apart. Correct {instead} instead, and the account follows. Nothing was posted.',
                          {'line': n, 'account': posting['account']})


def _postings(lines) -> list:
    """The typed lines, each checked; every account that is not in the chart is named at once."""
    from django.core.exceptions import ValidationError
    from apps.accounts.services.chart import require_accounts
    if not isinstance(lines, list) or len(lines) < 2 or not all(isinstance(line, dict) for line in lines):
        raise Refused(400, 'lines_required',
                      'A journal entry has two lines or more: "lines": [{"account": "…", "debit": 5}, '
                      '{"account": "…", "credit": 5}]. Nothing was posted.', 'lines')
    out = []
    for n, line in enumerate(lines, 1):
        debit, credit = _figure(line.get('debit'), 'debit', n), _figure(line.get('credit'), 'credit', n)
        if bool(debit) == bool(credit):
            raise Refused(400, 'one_side_a_line', f'Line {n} needs a debit or a credit, and not both. Nothing was posted.',
                          {'line': n})
        out.append({'account': line.get('account'), 'debit': debit, 'credit': credit})
    try:
        require_accounts((f'line {n}', p['account']) for n, p in enumerate(out, 1))
    except ValidationError as e:
        raise Refused(400, 'account_unknown', ' '.join(e.messages) + ' Nothing was posted.', 'account') from e
    _refuse_control_accounts(out)
    return out


def journal_entry(ctx) -> Dict[str, Any]:
    """Post a balanced entry a person typed, with its memo. Corrected only by gl_journal~reverse_entry."""
    from apps.accounts.services.journalize import journalize_manual
    memo = str(ctx.data.get('memo') or '').strip()
    if not memo:
        raise Refused(400, 'memo_required', 'Say what this entry is for, in "memo". Nothing was posted.', 'memo')
    if len(memo) > 255:
        raise Refused(400, 'memo_too_long', f'The memo is {len(memo)} characters; a journal row holds 255. Nothing was '
                      f'posted.', 'memo')
    postings = _postings(ctx.data.get('lines'))
    debits, credits = sum(p['debit'] for p in postings), sum(p['credit'] for p in postings)
    if debits != credits:
        raise Refused(400, 'not_balanced', f'Debits are {debits:.2f} and credits are {credits:.2f}: they differ by '
                      f'{abs(debits - credits):.2f}. Nothing was posted.',
                      {'debits': float(debits), 'credits': float(credits)})
    posted = journalize_manual(postings, memo)
    first = posted['rows'][0]
    stock = _on_inventory(ctx, posted['rows'], memo)
    return {'entry': posted['entry'], 'created': posted['created'], 'journal_id': first.pk,
            'messages': _next_period(first) + stock,
            'process_note': f"Manual {'inventory value' if stock else 'journal'} entry {posted['entry']}: {memo}"}


def _on_inventory(ctx, rows, memo: str) -> list:
    """An entry that sets an inventory account says so on each of its rows; what the person is told. [] for any other."""
    from apps.accounts.models import GlAccount, GlJournal
    from apps.core.services.comment_stamp import append_comment
    stock = set(GlAccount.objects.filter(used_for='inventory').values_list('ida', flat=True))     # check_gl_inventory's
    named = sorted({r.account for r in rows} & stock)
    if not named:
        return []
    for row in rows:
        append_comment(row, 'process', f'Manual inventory value entry: {memo}', user=getattr(ctx.actor, 'user', None), source='journal_entry')
        GlJournal.objects.filter(pk=row.pk).update(comments=row.comments)
    return [f"{rows[0].ida} is a manual inventory value entry on {', '.join(named)}. The stock itself is unchanged, so the balance check "
            'lists the difference while the entry stands.']


def _next_period(row) -> list:
    """What the person is told when the period they are in is closed and the row went to the next one."""
    if row.dt_document <= row.dt_journaled:
        return []
    from apps.accounts.services.period_close import day_name
    from apps.transactions.services.time_sheet import company_day
    return [f'{row.ida} is dated {day_name(company_day(row.dt_document))}: the present period is closed']


def reverse_entry(ctx) -> Dict[str, Any]:
    """Post the exact opposite of a manual entry, row for row, each naming the row it takes back."""
    from apps.accounts.models import GlJournal
    from apps.accounts.services.journalize import MANUAL
    from apps.accounts.services.ledger_balance import reverse_gl_rows
    from apps.core.services.comment_stamp import append_comment
    row = ctx.obj
    reason = str(ctx.data.get('reason') or '').strip()
    if row.source_model != MANUAL:
        raise Refused(409, 'not_a_manual_entry',
                      f'{row.ida} is itself a reversal. To put the entry back, post it again.'
                      if row.source_model == f'{MANUAL}_reversal' else
                      f'{row.ida} was posted from {row.source_model or "another source"} {row.source_id or ""}. '
                      f'A record\'s entry is corrected on the record: unjournalize it with a reason.', row.pk)
    if not reason:
        raise Refused(400, 'reason_required', 'Say why this entry is reversed: the reason stays in the journal.', 'reason')
    rows = list(GlJournal.objects.select_for_update().filter(source_model=MANUAL, source_id=row.source_id).order_by('pk'))
    count = reverse_gl_rows(MANUAL, row.source_id, source='manual', note=f'Reverses {row.ida}: {reason}'[:255])
    if not count:
        raise Refused(409, 'already_reversed', f'{row.ida} is already reversed.', row.pk)
    for each in rows:
        append_comment(each, 'process', f'Reversed: {reason}', user=getattr(ctx.actor, 'user', None), source='reverse_entry')
        GlJournal.objects.filter(pk=each.pk).update(comments=each.comments)
    opposite = GlJournal.objects.filter(reversal_of=row.pk).get()
    return {'entry': row.ida, 'reversed': count, 'journal_id': opposite.pk, 'messages': _next_period(opposite)}


def register() -> None:
    from apps.core.services import access
    from apps.core.services.verbs import register_command
    register_command('gl_account', 'journal_entry', journal_entry, roles=access.ACCOUNTING_ROLES,
                     says=('entry', 'created', 'journal_id', 'messages'), makes=('gl_journal',))
    register_command('gl_journal', 'reverse_entry', reverse_entry, roles=access.ACCOUNTING_ROLES,
                     says=('entry', 'reversed', 'journal_id', 'messages'))
