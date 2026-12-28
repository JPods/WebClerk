"""Commands on an invoice's money: POST /wcapi/invoice/<id>/apply_balance/, and beside it add_cash, unapply
and transfer_credit. They are the only way a person applies, moves or takes back a payment (L2b-006).

Bill, 2026-09-26: applying a customer's money to an invoice is ordinary commerce, "nothing
special. Any company should be able to quickly do the same with any customer." One
command, whose payload picks the rule; more rules will follow, each a named case here
(one source, an iteration library of rules — not parallel endpoints).

Rules
- ``oldest`` (no payload): the customer's available Cash, oldest first, up to the invoice
  balance. What it does not cover stays open.
- ``cash`` (``{"cash_id": n, "amount": x}``): that payment's stated amount to this invoice. The one
  rule a receipt has: a vendor's prepayment used on its bill (Bill, 2026-12-20, Q417).
Both carry the document's sign: a credit memo (a negative invoice) is cleared by cash paid out, so the
amounts applied to it are negative (Bill, 2026-12-20). The cash's own amount is positive (Q540).

Every application goes through ``apply_cash_to_invoice`` — the one checked path (the cash row
lock, the customer match, the journal's available). received is never written here; it is
Σ of the applications (fix #2).

Lock order: the command holds the invoice (run_command locks its record) and then each
cash, in pk order; the cash-side apply (and a card settling) takes cash, then invoice. Two
applies racing on one invoice from opposite sides can deadlock; Postgres aborts one and the
caller retries. The full fix lets a command lock its cash before the record (run_command);
recorded as an open item, not hidden (Fable, 2026-09-26).
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, List

from apps.core.services.door import Refused

RULES = ('oldest', 'cash')


def _d(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(Decimal('0.01'))


def _balance(invoice) -> Decimal:
    return _d((invoice.totals or {}).get('balance'))


def _apply(doc, cash_id: int, amount: Decimal, reason: str, acted_by) -> Dict[str, Any]:
    """One application through the checked path. ValueError when it refuses; the result says
    whether it applied or only queued (Pending._apply_cash queues only on a locked row; any
    other failure raises)."""
    from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice
    from apps.transactions.services.cash.cash_pending_receipt import apply_cash_to_receipt
    apply_cash = apply_cash_to_receipt if doc._meta.model_name == 'receipt' else apply_cash_to_invoice
    result = apply_cash(cash_id, doc.pk, amount, reason=reason, acted_by=acted_by)
    return {'cash_id': cash_id, 'amount': float(amount),
            'state': 'applied' if result.get('applied') else 'queued'}


def _rule_oldest(ctx, invoice, acted_by) -> List[Dict[str, Any]]:
    from apps.transactions.models import Cash
    if ctx.model_key != 'invoice':
        raise Refused(400, 'cash_id_required', 'Name the payment: {"cash_id": n, "amount": x}.')
    if not invoice.customer_id:
        raise Refused(400, 'customer_required',
                      f'Invoice {invoice.pk} names no customer, so it has no balance to draw on.')
    from django.db import transaction
    from apps.accounts.services.terms_ledger import cash_account_of
    from apps.transactions.services.cash.cash_pending import _queued_net, refresh_cash_available
    remaining = _balance(invoice)
    sign = -1 if remaining < 0 else 1           # a credit memo takes cash paid out
    applied = []
    # The customer's payments this caller could change by a save, and no other (review change 2:
    # the rule picked every payment of the customer, whoever asked).
    from apps.core.services.verbs import changeable
    ids = list(changeable(ctx.actor, 'cash')
               .filter(customer_id=invoice.customer_id, available__gt=0,
                       type='cash-out' if sign < 0 else 'cash-in')
               .values_list('pk', flat=True))
    # Locked in pk order (one order for every caller), then used oldest first.
    funds = list(Cash.objects.select_for_update().filter(pk__in=ids).order_by('pk'))
    funds.sort(key=lambda c: (c.dt_created or 0, c.pk))
    reason = ctx.data.get('reason') or 'apply_balance: oldest first'
    for cash in funds:
        if remaining * sign <= 0:
            break
        if cash_account_of(cash, cash.invoice) != ('AR', invoice.customer_id, None):
            continue                            # no money, an expense, or a vendor's payment
        # What the journal says it has now, less what is already queued (not the pre-read number).
        refresh_cash_available(cash, before_use=True)
        take = sign * min(sign * (cash.signed_available - _queued_net(cash)), sign * remaining)
        if take * sign <= 0:
            continue
        try:
            with transaction.atomic():          # a refused application undoes only itself;
                entry = _apply(invoice, cash.pk, take, reason, acted_by)   # the rest stands
        except ValueError as e:
            applied.append({'cash_id': cash.pk, 'amount': float(take), 'state': 'refused',
                            'reason': str(e)})
            continue
        applied.append(entry)
        if entry['state'] == 'applied':
            remaining -= take
    return applied


def _rule_cash(ctx, doc, acted_by) -> List[Dict[str, Any]]:
    cash_id, name = ctx.data.get('cash_id'), ctx.model_key.title()
    amount = _d(ctx.data.get('amount'))
    if not cash_id:
        raise Refused(400, 'cash_id_required', 'Name the payment: {"cash_id": n, "amount": x}.')
    if not amount:
        raise Refused(400, 'amount_required', 'Say how much of the payment to apply: "amount".')
    _may_use_cash(ctx.actor, int(cash_id))
    balance = _balance(doc)
    if abs(amount) > abs(balance) and (amount > 0 or balance < 0):      # the rest is the cash door's check
        raise Refused(400, 'amount_exceeds_balance',
                      f'{name} {doc.pk} has {balance} open; {amount} was asked. Nothing was '
                      f'applied.', {'balance': float(balance), 'amount': float(amount)})
    try:
        return [_apply(doc, int(cash_id), amount,
                       ctx.data.get('reason') or f'apply_balance: cash {cash_id}', acted_by)]
    except ValueError as e:                     # the named payment was refused: coached 409
        raise Refused(409, 'apply_refused', f'Cash {cash_id} was not applied to {name.lower()} '
                      f'{doc.pk}: {e}', {'cash_id': cash_id, 'amount': float(amount)})


def _may_use_cash(actor, cash_id: int) -> None:
    """Naming a payment moves a Cash record: it must be one the actor could change by a save.
    That the role edits Cash at all is the door's check (the registration's ``writes``); a
    payment outside the actor's rows answers 404, never another party's details."""
    from apps.core.services.verbs import changeable
    if not changeable(actor, 'cash').filter(pk=cash_id).exists():
        raise Refused(404, 'not_found', 'Payment not found', {'cash_id': cash_id})


_RULE_FNS = {'oldest': _rule_oldest, 'cash': _rule_cash}


def apply_balance(ctx) -> Dict[str, Any]:
    """Apply money to this invoice or receipt by a rule (see the module docstring)."""
    doc = ctx.obj
    rule = ctx.data.get('rule') or ('cash' if ctx.data.get('cash_id') else 'oldest')
    if rule not in _RULE_FNS:
        raise Refused(400, 'unknown_rule', f'apply_balance has no rule {rule!r}; rules: '
                      f'{", ".join(RULES)}.', {'rules': list(RULES)})
    acted_by = getattr(ctx.actor, 'user_id', None)
    applied = _RULE_FNS[rule](ctx, doc, acted_by)
    doc.refresh_from_db()
    t = doc.totals or {}
    return {'rule': rule, 'applied': applied, 'received': t.get('received'), 'paid': t.get('paid'),
            'balance': t.get('balance'), 'cash_state': t.get('cash_state')}


# ── add_cash: a Cash from the document, applied in the same transaction ─────────────

#: Where the new Cash points, and how it is applied, per document (Bill, 2026-09-26, release #9).
#: amount in the payload is what this document is paid (+) or credited (−). The Cash it makes is
#: positive and its type is the direction: ``pays`` is the type that pays this document, and an amount
#: that credits it (a refund on a credit memo, money back from a vendor) is the other one.
ADD_CASH_SIDES = {
    'invoice': {'party': 'customer_id', 'link': 'invoice_id', 'pays': 'cash-in', 'apply': 'invoice'},
    'receipt': {'party': 'vendor_id', 'link': 'receipt_id', 'pays': 'cash-out', 'apply': 'receipt'},
    'order':   {'party': 'customer_id', 'link': None, 'pays': 'cash-in', 'apply': None},   # a deposit
}


def add_cash(ctx) -> Dict[str, Any]:
    """POST /wcapi/<invoice|receipt|order>/<id>/add_cash/ {amount ±, method, reference, reason, date,
    write_off_rest?}. write_off_rest (invoice): write off what the applied payment leaves open.

    Bill, 2026-09-26: one service — the Cash is saved through the standard save (save_record,
    as the acting person: their rights, enumerated fields, hooks), then the command base applies
    it. The apply is completely after the save: a refused apply leaves the Cash saved and
    available, and the answer says why it did not apply (Bill's correction, same day). The apply
    runs in its own savepoint, so a refusal undoes only the application.
    An order's Cash is a deposit: unapplied, parent_model='order', and it follows the order to
    its invoice (cash_door.relink_deposits).
    """
    from apps.core.services.save import save_record
    from apps.transactions.models import Cash
    doc = ctx.obj
    model_key = ctx.model_key
    side = ADD_CASH_SIDES[model_key]
    amount = _d(ctx.data.get('amount'))
    if amount == 0:
        raise Refused(400, 'amount_required', 'Say how much: "amount" (+ pays the document, − credits it).')
    party_key = side['party']
    party_id = getattr(doc, party_key, None)
    if not party_id and model_key == 'receipt' and getattr(doc, 'contact_id', None):
        # No vendor: the payee is the receipt's contact (a Small-Sting's filer, Bill 2026-10-22).
        party_key, party_id = 'contact_id', doc.contact_id
    if model_key == 'receipt':
        # A sting under review (or rejected) is not paid: refused before any Cash is saved.
        from apps.accounts.services.small_sting import sting_payment_refusal
        why_not = sting_payment_refusal(doc)
        if why_not:
            raise Refused(409, 'sting_not_payable', why_not, {'receipt_id': doc.pk})
    if not party_id:
        who = 'customer' if side['party'] == 'customer_id' else 'vendor'
        raise Refused(400, f'{who}_required', f'{model_key.title()} {doc.pk} names no {who}; '
                      f'money needs a party.')
    if side['apply']:
        balance = _balance(doc)
        if amount > 0 and amount > balance:     # a credit (−) is judged by the cash door's check
            raise Refused(400, 'amount_exceeds_balance',
                          f'{model_key.title()} {doc.pk} has {balance} open; {amount} was asked. '
                          f'Nothing was added.', {'balance': float(balance), 'amount': float(amount)})
    reason = (ctx.data.get('reason') or '').strip()
    other = {'cash-in': 'cash-out', 'cash-out': 'cash-in'}
    cash_data = {'model_name': 'cash', party_key: party_id, 'amount': str(abs(amount)),
                 'type': side['pays'] if amount > 0 else other[side['pays']],
                 'method': ctx.data.get('method') or 'manual',
                 'reference_number': ctx.data.get('reference') or '',
                 'status': 'complete'}
    if ctx.data.get('date'):
        cash_data['dt_cash'] = ctx.data['date']       # when the money was received (ISO)
    if getattr(doc, 'contact_id', None):
        cash_data['contact_id'] = doc.contact_id
    if side['link']:
        cash_data[side['link']] = doc.pk
    else:
        cash_data.update({'parent_model': model_key, 'parent_id': doc.pk})
    saved = save_record(ctx.actor, cash_data)
    cash = Cash.objects.get(pk=saved.obj_id)
    if reason:
        from apps.core.services.comment_stamp import append_comment
        append_comment(cash, 'process', reason, user=getattr(ctx.actor, 'user_id', None))
        Cash.objects.filter(pk=cash.pk).update(comments=cash.comments)

    # Complete from the start, so no status moves to send its email (Bill, 2026-12-20, Q447).
    from apps.transactions.services.notify_email import TransactionEmailService
    TransactionEmailService.after_commit(cash)

    applied = None
    if side['apply']:
        from django.db import transaction
        acted_by = getattr(ctx.actor, 'user_id', None)
        why = reason or f'add_cash on {model_key} {doc.pk}'
        try:
            with transaction.atomic():           # the application alone; the Cash stands
                applied = _apply(doc, cash.pk, amount, why, acted_by)
        except ValueError as e:
            from apps.transactions.services.cash.cash_pending import ADJUSTMENT_METHODS
            if cash.method in ADJUSTMENT_METHODS:
                # A write-off (discount, FX…) is an internal company record: it is never refused
                # (Bill, 2026-09-26). If applying it fails, that is a fault — fail loudly and take
                # it back, never leave it standing as a credit that does not exist.
                raise Refused(409, 'adjustment_failed',
                              f'The {cash.method.replace("-", " ")} could not be applied to '
                              f'{model_key} {doc.pk}: {e}. Nothing was recorded.',
                              {'method': cash.method, 'amount': float(amount)})
            applied = {'cash_id': cash.pk, 'amount': float(amount), 'state': 'refused',
                       'reason': f'Saved, not applied to {model_key} {doc.pk}: {e}. The cash is '
                                 f'available to apply.'}
    doc.refresh_from_db()
    written_off = None
    if (ctx.data.get('write_off_rest') and model_key == 'invoice'
            and (applied or {}).get('state') == 'applied'):
        # The payment and the write-off of what it leaves are one action: this command runs in
        # one transaction, so both stand or neither does (Bill, 2026-10-25: actions always
        # balance). The screen sent them as two requests; the first timed out, the second
        # never went, and the invoice kept 1.17 open.
        rest = _balance(doc)
        if rest > 0:
            from types import SimpleNamespace
            written_off = add_cash(SimpleNamespace(
                actor=ctx.actor, model_key=model_key, obj=doc,
                data={'amount': str(rest), 'method': 'write-off',
                      'reason': reason or f'written off with cash {cash.pk}'}))
            written_off = {'cash_id': written_off['cash_id'], 'amount': float(rest)}
            doc.refresh_from_db()
    t = doc.totals or {}
    messages = []
    if model_key == 'invoice' and doc.status == 'planned':
        # Allowed, and coached (Bill, 2026-11-08: "our job is to accurately account for values,
        # not police user behaviors. We can guide but not create barriers").
        messages.append(f'Invoice {doc.ida or doc.pk} is still planned: release it so the payment '
                        f'counts against a billed invoice.')
    return {'cash_id': cash.pk, 'cash_amount': float(cash.amount), 'applied': applied,
            'written_off': written_off, 'deposit': side['apply'] is None,
            'balance': t.get('balance'), 'received': t.get('received'), 'paid': t.get('paid'),
            'messages': messages}


def _money_answer(doc) -> Dict[str, Any]:
    doc.refresh_from_db()
    return {k: (doc.totals or {}).get(k) for k in ('received', 'paid', 'balance', 'cash_state')}


def unapply(ctx) -> Dict[str, Any]:
    """POST /wcapi/<invoice|receipt>/<id>/unapply/ {pending_id, reason}: one application of this document
    undone by a reversing record that names the person; one that still waited is closed."""
    from apps.core.models.pending import Pending
    from apps.transactions.services.cash import cash_door
    from apps.transactions.services.cash.cash_pending import unapply_cash_application
    doc = ctx.obj
    purpose = cash_door.AP if ctx.model_key == 'receipt' else cash_door.AR
    asked = str(ctx.data.get('pending_id') or '')
    pending = Pending.objects.filter(pk=int(asked), purpose=purpose, **{
        f'changes__{cash_door._target_key(purpose)}': doc.pk}).first() if asked.isdigit() else None
    if pending is None:
        raise Refused(404, 'not_found', f'{ctx.model_key.title()} {doc.pk} has no such application. Name one of its '
                      f'own: {{"pending_id": n}}.', {'pending_id': ctx.data.get('pending_id')})
    try:
        out = unapply_cash_application(pending.pk, ctx.data.get('reason') or '', acted_by=ctx.actor.user_id)
    except (ValueError, cash_door.CashDoorError) as e:
        raise Refused(409, 'unapply_refused', f'Nothing was unapplied: {e}', {'pending_id': pending.pk})
    return {'pending_id': pending.pk, 'state': out['state'], 'reversal_id': out['reversal_id'],
            'amount': out.get('amount', 0), **_money_answer(doc)}


def transfer_credit(ctx) -> Dict[str, Any]:
    """POST /wcapi/invoice/<credit memo id>/transfer_credit/ {invoice_id, amount, reason}: the memo's credit used
    on another invoice of the same customer, one the caller could change by a save."""
    from apps.core.services.verbs import changeable
    from apps.transactions.services.cash import cash_pending
    memo, asked, amount = ctx.obj, str(ctx.data.get('invoice_id') or ''), _d(ctx.data.get('amount'))
    if not amount:
        raise Refused(400, 'amount_required', 'Say how much of the credit to use: "amount".')
    if not asked.isdigit() or not changeable(ctx.actor, 'invoice').filter(pk=int(asked)).exists():
        raise Refused(404, 'not_found', 'Invoice not found. Name the invoice the credit goes to: {"invoice_id": n}.',
                      {'invoice_id': ctx.data.get('invoice_id')})
    try:
        out = cash_pending.transfer_credit(ctx.actor, memo.pk, int(asked), amount, ctx.data.get('reason') or '')
    except ValueError as e:
        raise Refused(409, 'transfer_refused', f'No credit was moved: {e}', {'invoice_id': int(asked)})
    return {**out, 'amount': float(abs(amount)), **_money_answer(memo)}


def register() -> None:
    from apps.core.services import access
    from apps.core.services.verbs import PARTY_POSTS, Holds, register_command
    money = {key: f'totals.{key}' for key in ('received', 'paid', 'balance', 'cash_state')}
    # One application: of a payment the caller may read, or it is left out of the answer.
    application = Holds('cash', by='cash_id', shows={'amount': 'amount'}, says=('state', 'reason'))
    for model_key in ('invoice', 'receipt'):
        register_command(model_key, 'apply_balance', apply_balance, says=('rule',), shows=money,
                         holds={'applied': application}, writes=('cash',),
                         posts=(*PARTY_POSTS, 'gl_journal', 'alice_observation', 'purchase'))
        # Accounting's and an admin's, as before (whether every role that may apply may undo is Bill's, Q576).
        register_command(model_key, 'unapply', unapply, says=('pending_id', 'reversal_id', 'state'),
                         shows={**money, 'amount': 'totals.balance'}, writes=('cash',), roles=access.ACCOUNTING_ROLES,
                         posts=(*PARTY_POSTS, 'gl_journal', 'alice_observation', 'purchase', 'pending'))
    register_command('invoice', 'transfer_credit', transfer_credit, says=('cash_id', 'applications'),
                     shows={**money, 'amount': 'totals.balance'}, writes=('cash',), makes=('cash',),
                     roles=access.ACCOUNTING_ROLES, posts=(*PARTY_POSTS, 'pending'))
    for model_key in ADD_CASH_SIDES:
        register_command(model_key, 'add_cash', add_cash, says=('cash_id', 'messages'), writes=('cash',),
                         posts=(*PARTY_POSTS, 'setting', 'contact'), shows={
            'cash_amount': 'totals.received', 'applied': 'totals.received', 'deposit': 'totals.received',
            'received': 'totals.received', 'paid': 'totals.paid', 'written_off': 'totals.balance',
            'balance': 'totals.balance'})
