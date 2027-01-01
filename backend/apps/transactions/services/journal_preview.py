"""The journal entry a document makes — before it posts, and after (Bill, 2026-10-27).

POST /wcapi/<invoice|cash|receipt|workorder>/<id>/journal_preview/

The flight simulator teaches double entry: an invoice, its cash and a receipt each become a
journal entry, every line an account debited or credited with its $. A teaching tool, not an
accounting one — so the preview is never a second copy of the posting rules: it runs the real
journalize for the document inside a transaction, reads the GL rows that wrote, and rolls the
transaction back. What the preview shows is what Post (the journalize command) will write.
A document already posted shows the rows that stand (a reversed pair is not standing).

Answer: {posted, entries: [{account, name, debit, credit, purpose}], debits, credits,
balanced, note, held, headline, headline_amount}. held is the status that keeps it out of the GL
(journal_blocks), or ''. headline names what happened (headline_of) and
headline_amount how much, so a screen never works it out from account names. note says why there is nothing to post (on hold, already posted, nothing
received), in the poster's own words.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, List

from django.db import transaction

#: The documents the console journalizes, and the poster each one uses.
JOURNAL_MODELS = ('invoice', 'cash', 'receipt', 'workorder')


def poster(model_key: str):
    from apps.accounts.services import journalize as posting
    return {'invoice': posting.journalize_invoice, 'cash': posting.journalize_cash,
            'receipt': posting.journalize_receipt, 'workorder': posting.journalize_workorder}[model_key]


def _entries(rows) -> List[Dict[str, Any]]:
    from apps.accounts.models import GlAccount
    names = dict(GlAccount.objects.filter(ida__in={r.account for r in rows}).values_list('ida', 'name'))
    return [{'account': r.account, 'name': names.get(r.account, r.account),
             'debit': float(r.debit or 0), 'credit': float(r.credit or 0), 'purpose': r.purpose or '',
             'note': r.note or ''}
            for r in rows]


def _standing(model_key: str, pk: int):
    """The rows this document posted that still stand: not a reversal, not reversed."""
    from apps.accounts.models import GlJournal
    rows = GlJournal.objects.filter(source_model=model_key, source_id=pk)
    # A reversal is posted under its own source (invoice_reversal) and names the row it takes back.
    reversed_ids = set(GlJournal.objects.filter(reversal_of__in=rows.values('pk')).values_list('reversal_of', flat=True))
    return [r for r in rows.filter(reversal_of__isnull=True).order_by('pk') if r.pk not in reversed_ids]


def headline_of(document) -> tuple:
    """(what happened, how much) for a document's entry, read from the document as the poster reads it: an
    invoice debits receivables with its total, a receipt credits the payable with its received lines, a cash
    moves its amount. The accounts do not say it: a customer may have a receivables account of their own.
    ('', 0) for a workorder, whose entry owes nobody."""
    from apps.accounts.services.journalize import ADJUSTMENT_ROLES, receipt_payable
    kind = document._meta.model_name
    if kind == 'invoice':
        total = Decimal(str((document.totals or {}).get('total', 0) or 0))
        return ('customer_credited' if total < 0 else 'customer_owes'), abs(total)
    if kind == 'receipt':
        owed = receipt_payable(document.lines.all())
        if document.source_type == 'small-sting':
            return 'fine_owed', owed
        return ('vendor_credited' if owed < 0 else 'vendor_owed'), abs(owed)
    if kind == 'cash':
        amount = Decimal(str(document.amount or 0))
        if (document.method or '').lower() in ADJUSTMENT_ROLES:
            return 'written_off', amount
        return ('paid_out' if document.is_paid_out else 'customer_paid'), amount
    return '', Decimal('0')


def preview_for(model_key: str, pk: int, actor=None) -> Dict[str, Any]:
    """The entry ``model_key`` ``pk`` will post (the real posting, rolled back), or the rows that
    stand if it posted already. The command below and the Journalize reports both read this.
    ``warning`` is what the person should know before it posts; its amounts are for an ``actor`` (the acting one
    when none is given) who may see them."""
    from apps.accounts.models import GlJournal
    standing = _standing(model_key, pk)
    if standing:
        entries, posted, note = _entries(standing), True, ''
    else:
        posted = False
        try:
            with transaction.atomic():
                last = GlJournal.objects.order_by('-pk').values_list('pk', flat=True).first() or 0
                # A receipt's preview shows the entry with its unallocated charges posted, and
                # says so: the person confirms them before Post writes it.
                result = (poster(model_key)(pk, post_unallocated=True) if model_key == 'receipt'
                          else poster(model_key)(pk))
                entries = _entries(list(GlJournal.objects.filter(pk__gt=last).order_by('pk')))
                transaction.set_rollback(True)      # a preview writes nothing
        except Exception as e:                      # noqa: BLE001 — what Post would refuse with
            result, entries = {'error': str(e)}, []
        note = '' if entries else (result.get('error') or result.get('status') or 'Nothing to post.')
    debits = sum((Decimal(str(e['debit'])) for e in entries), Decimal('0'))
    credits = sum((Decimal(str(e['credit'])) for e in entries), Decimal('0'))
    answer = {'posted': posted, 'entries': entries, 'debits': float(debits), 'credits': float(credits),
              'balanced': debits == credits, 'note': note,
              'held': '' if posted else (result.get('held') or '')}      # the status that keeps it out of the GL
    from apps.core.services.door import acting_actor
    from apps.core.services.verbs import open_to
    actor = actor or acting_actor()
    answer['may_post'] = open_to(actor, 'journalize', model_key)     # whether the page offers Post
    if not posted and entries and result.get('missing_cost'):
        from apps.accounts.services.missing_cost import sees_cost, warning
        answer['warning'] = warning(result['missing_cost'], figures=sees_cost(actor))
    unallocated = {} if posted else (result.get('unallocated') or {})
    if unallocated:
        answer['unallocated'] = unallocated
        answer['warning'] = ('Charges no line carries will post to their own accounts, not to inventory: '
                             + ', '.join(f'{comp} {amount:,.2f}' for comp, amount in unallocated.items())
                             + '. Run spread on the receipt to put them on its lines.')
    return answer


def journal_preview(ctx) -> Dict[str, Any]:
    kind, amount = headline_of(ctx.obj)
    return {**preview_for(ctx.model_key, ctx.obj.pk), 'headline': kind, 'headline_amount': float(amount)}


def register() -> None:
    from apps.core.services.verbs import Holds, register_command
    # What a receipt's charges that no line carries come to, by kind: its totals.unallocated.
    unallocated = Holds('receipt', shows={kind: f'totals.unallocated.{kind}'
                                          for kind in ('duty', 'freight', 'handling', 'vat')})
    for model_key in JOURNAL_MODELS:
        register_command(model_key, 'journal_preview', journal_preview,
                         says=('posted', 'debits', 'credits', 'balanced', 'note', 'warning', 'headline', 'held'),
                         shows={'headline_amount': 'amount' if model_key == 'cash' else 'totals.total'},
                         holds={'entries': Holds('gl_journal', needed=True, shows={'name': 'account'}),
                                'unallocated': unallocated},
                         tells=('may_post',),
                         # Posted to work the entries out, and undone: a preview keeps nothing.
                         posts=('gl_journal', 'products.inventorymovement', 'accounts.erosion'))
