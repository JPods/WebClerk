"""Cash pending service — one-path cash application via Pending model.

Every cash application flows through a Pending record with
purpose='cash-application'. Same model as inventory pending,
different purpose. One Pending model, many purposes.

If the invoice is unlocked, Pending.try_apply() fires immediately.
If locked, stays queued (dt_processed=0) for celery.

changes JSON schema:
    {
        "cash_id": int,
        "invoice_id": int,
        "amount": float,
        "reason": str,
        "contact_id": int|null,
        "state": "pending"|"applied"|"canceled",
        "dt_applied": str|null,
    }
"""
from __future__ import annotations

import logging
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Dict, Optional

from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

from apps.core.models.pending import CASH_PURPOSE

# System item IDAs for cash adjustments
SYS_DISCOUNT = 'SYS-DISCOUNT'
SYS_WRITEOFF = 'SYS-WRITEOFF'
SYS_FXDIFF = 'SYS-FXDIFF'


# ── Balances: one rule ───────────────────────────────────────────────
# invoice received  = Σ applied cash-application amounts for the invoice
# invoice balance   = total − received
# cash available    = amount − Σ applied amounts from that cash (each in the cash's own direction)
# Nothing increments; everything is recomputed from the application records.

def _d(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(Decimal('0.01'))


def _sign(value: Decimal) -> int:
    return (value > 0) - (value < 0)


def _applied(**match) -> Decimal:
    from django.db.models import DecimalField, Sum
    from django.db.models.fields.json import KeyTextTransform
    from django.db.models.functions import Cast
    from apps.core.models.pending import Pending

    filters = {f'changes__{k}': v for k, v in match.items()}
    total = (
        Pending.objects.filter(purpose=CASH_PURPOSE, changes__state='applied', **filters)
        .annotate(amt=Cast(KeyTextTransform('amount', 'changes'), DecimalField(max_digits=14, decimal_places=2)))
        .aggregate(s=Sum('amt'))['s']
    )
    return _d(total)


def _committed(**match) -> Decimal:
    """Applied **plus queued** — what the cash is already spoken for at creation time.

    ``_applied`` answers what has moved. A check at creation has to count what is about to
    move as well: two queued applications of the same cash each passed alone, and together
    they spent it twice (Fable, 2026-09-21). The appliers no longer check at all (Rule 10),
    so this is the only place it is asked.
    """
    from apps.core.models.pending import Pending

    filters = {f'changes__{k}': v for k, v in match.items()}
    queued = Decimal('0')
    for p in Pending.objects.filter(purpose=CASH_PURPOSE, dt_processed=0,
                                    changes__state='pending', **filters):
        queued += _d((p.changes or {}).get('amount'))
    return _applied(**match) + queued


def money_refunded(cash) -> Decimal:
    """The customer's money that left this cash as a refund (recorded as the gateway made it): all of it but the part
    taken from the surcharge. A refund reverses the cash's applications — and the money is gone, so it is spent: it
    never becomes available to apply again (Fable review of the money commands, 2026-09-24)."""
    meta = cash.metadata if isinstance(cash.metadata, dict) else {}
    return Decimal(sum(refund_parts(r)[0] for r in meta.get('refunds') or [])) / 100


def surcharge_in(cash) -> Decimal:
    """The card surcharge inside a Cash's amount: income of ours (journalize posts it so), never the customer's money
    to apply. 0 for a Cash with none, and for a fee of another kind (audit L2c-001, 2026-12-28)."""
    meta = cash.metadata if isinstance(getattr(cash, 'metadata', None), dict) else {}
    fees = meta.get('processing_fees') or []
    if _d(cash.signed_amount) <= 0 or not any(isinstance(f, dict) and f.get('type') == 'dual-pricing-surcharge' for f in fees):
        return Decimal('0')
    return _d(cash.fee_amount)


def refund_parts(refund) -> tuple:
    """(cents of the customer's money, cents of the surcharge) of one entry of metadata.refunds, as the person who
    refunded it chose (Bill, 2026-12-28, Q819)."""
    surcharge = int(refund['surcharge_cents'])
    return int(refund['amount_cents']) - surcharge, surcharge


def left_to_refund(cash) -> tuple:
    """(cents of the customer's money, cents of the surcharge) of a payment that no refund has taken yet."""
    meta = cash.metadata if isinstance(cash.metadata, dict) else {}
    surcharge = int(surcharge_in(cash) * 100)
    money = int(_d(cash.amount) * 100) - surcharge
    for refund in meta.get('refunds') or []:
        took = refund_parts(refund)
        money, surcharge = money - took[0], surcharge - took[1]
    return money, surcharge


def split_in_proportion(cash, cents: int) -> tuple:
    """(money, surcharge) of a refund of ``cents``, in the proportion of what is left of each: what the refund form
    shows until the person changes it. All that is left takes all of both."""
    money, surcharge = left_to_refund(cash)
    part = int((Decimal(cents) * surcharge / (money + surcharge)).quantize(Decimal('1'), ROUND_HALF_UP)) if surcharge else 0
    return cents - part, part


def _check_policy(invoice, kind: str, value: Decimal) -> None:
    """The company's policy for adjustments, if it has one (company profile
    config.cash_policy): {discount_limit, discount_limit_pct}. No policy = the user decides.
    A write-off has no limit (Bill, 2026-09-26: no limit on bad debt, no clearing service)."""
    from apps.core.models import Setting
    company = Setting.objects.filter(purpose='wc:company_profile').first()
    policy = ((company.config or {}).get('cash_policy') or {}) if company else {}
    total = _d((invoice.totals or {}).get('total'))
    limit = policy.get(f'{kind}_limit')
    if limit not in (None, '') and value > _d(limit):
        raise ValueError(f"Company policy: a {kind.replace('-', ' ')} may not exceed {_d(limit)} (asked {value})")
    pct = policy.get(f'{kind}_limit_pct')
    if pct not in (None, '') and total and value > (total * _d(pct) / 100).quantize(Decimal('0.01')):
        raise ValueError(f"Company policy: a {kind.replace('-', ' ')} may not exceed {pct}% of the invoice (asked {value} of {total})")


# A settlement adjustment settles the balance without money: it is a cash-side event,
# and the invoice total keeps meaning what was sold. 'discount' joined them 2026-09-22
# (Bill): it used to write a negative invoice line, which changed the total — impossible
# on a journalized invoice, which is exactly when a settlement discount is taken.
ADJUSTMENT_METHODS = ('write-off', 'small-balance', 'fx-gain', 'fx-loss', 'discount')


def _applied_split(**match):
    """(money received, adjustments) applied — both settle the balance, only one is cash."""
    from apps.core.models.pending import Pending
    total = _applied(**match)
    filters = {f'changes__{k}': v for k, v in match.items()}
    adjusted = Decimal('0')
    for p in Pending.objects.filter(purpose=CASH_PURPOSE, changes__state='applied',
                                    changes__kind__in=ADJUSTMENT_METHODS, **filters):
        adjusted += _d((p.changes or {}).get('amount'))
    return total - adjusted, adjusted



def record_application_event(document, pending, changes, cash=None) -> None:
    """Append the application to the document it settled.

    The ledger says how deep the water is; this says how it got there (Bill, 2026-09-20).
    The pending's uuid is the event id, so an apply that runs twice records once.

    Called inside the apply's atomic block, with the document already locked, so the
    money and the record of it land together.
    """
    from datetime import datetime, timezone as _tz

    if document is None or not hasattr(document, 'events'):
        return
    event_id = str(getattr(pending, 'uuid', '') or pending.pk)
    events = list(document.events or [])
    if any(isinstance(e, dict) and e.get('id') == event_id for e in events):
        return

    kind = (changes or {}).get('kind') or 'cash-application'
    events.append({
        'id': event_id,
        'kind': 'adjustment' if kind in ADJUSTMENT_METHODS else 'cash-application',
        'method': kind,
        'dt': int(datetime.now(_tz.utc).timestamp() * 1000),
        'by': (changes or {}).get('acted_by') or '',
        'amount': float(_d((changes or {}).get('amount'))),
        'cash_id': (changes or {}).get('cash_id'),
        'cash_ida': getattr(cash, 'ida', None) if cash is not None else None,
        'reason': (changes or {}).get('reason') or '',
        'pending_id': pending.pk,
    })
    document.events = events
    document.save(update_fields=['events', 'dt_modified', 'version'])

def note_application(pending, step: str, cash=None, target=None) -> None:
    """The readable audit line for one cash application (Bill, 2026-09-25).

    ``changes`` already holds cash_id and the document id; this says it in words, where a
    person and Alice read: ``comments.process`` on the Pending at every step (queued,
    applied, reversed, closed), and — once money moved — on the Cash ("applied to invoice
    68") and on the document ("received from cash 58"). Each line is keyed on the Pending
    and the step, so an apply that runs twice writes once. Saves ``comments`` only.
    """
    from apps.core.services.comment_stamp import append_comment
    from apps.transactions.models import Cash, Invoice, Receipt

    changes = pending.changes if isinstance(pending.changes, dict) else {}
    is_ap = pending.purpose == 'cash-application-receipt'
    kind, key = ('receipt', 'receipt_id') if is_ap else ('invoice', 'invoice_id')
    cash_id, target_id = changes.get('cash_id'), changes.get(key)
    if cash is None and cash_id:
        cash = Cash.objects.filter(pk=cash_id).first()
    if target is None and target_id:
        target = (Receipt if is_ap else Invoice).objects.filter(pk=target_id).first()
    amount = _d(changes.get('amount'))
    by = changes.get('acted_by') if isinstance(changes.get('acted_by'), int) else None
    cash_name = f"cash {cash_id}" + (f" ({cash.ida})" if cash is not None and cash.ida else "")
    doc_name = f"{kind} {target_id}" + (f" ({target.ida})" if target is not None and target.ida else "")
    reason = changes.get('cancel_reason') or changes.get('reason') or ''
    tail = f" — {reason}" if reason else ""
    if changes.get('reverses'):
        tail = f" (reverses #{changes['reverses']}){tail}"

    ref = f"Pending {pending.pk}"
    verb = 'reversed' if step == 'reversed' else 'applied'
    writes = [(pending, f"{step} {amount}: {cash_name} → {doc_name}{tail}", step)]
    if step in ('applied', 'reversed'):              # queued / closed: no money moved
        writes += [
            (cash, f"{amount} {verb} to {doc_name}, {ref}{tail}", f"pending:{pending.pk}:{step}"),
            (target, f"{amount} {'reversed from' if step == 'reversed' else 'received from'} "
                     f"{cash_name}, {ref}{tail}", f"pending:{pending.pk}:{step}"),
        ]
    for record, text, key in writes:
        if record is None:
            continue
        try:
            # Comments are written by update, not save: a save re-runs the Cash and
            # document receivers (ledger rebuild, Alice's event) for text, and a Pending
            # save would carry any in-memory change to ``changes`` with it (Fable). The
            # row's own comments are read first, so a copy loaded earlier loses nothing.
            model = type(record)
            record.comments = model.objects.filter(pk=record.pk).values_list(
                'comments', flat=True).first() or {}
            if append_comment(record, 'process', text, user=by, source='cash_door', key=key):
                model.objects.filter(pk=record.pk).update(comments=record.comments)
        except Exception as e:                       # the words never undo the money
            logger.warning("audit line for pending %s on %s %s not written: %s",
                           pending.pk, type(record).__name__, record.pk, e)


def cash_state(total: Decimal, received: Decimal) -> str:
    """open | partial | paid | credit | over — derived, never typed.

    over: applied cash exceeds the total (e.g. lines removed after cash was
    applied). The numbers no longer balance; Alice flags it for the user.
    """
    total, received = _d(total), _d(received)
    if total == received:
        return 'paid'
    if received == 0:
        return 'credit' if total < 0 else 'open'
    if _sign(received) != _sign(total) or abs(received) > abs(total):
        return 'over'
    return 'partial'


def refresh_invoice_cash(invoice) -> Dict[str, Any]:
    """Recompute received/balance/cash_state from applications, then ledgers and org."""
    from apps.transactions.services.pricing.totals_compute import update_received
    from apps.accounts.services.terms_ledger import allocate_received

    received, adjusted = _applied_split(invoice_id=invoice.pk)
    result = update_received(invoice, received, adjusted)
    allocate_received(invoice)
    return result


def available_by_journal(cash) -> Decimal:
    """What a cash still has to give: its amount less its surcharge and what its applications and refunds took."""
    from apps.transactions.services.cash.cash_pending_receipt import _applied as _applied_ap
    if not cash.holds_money:
        return Decimal('0')
    left = (_d(cash.signed_amount) - surcharge_in(cash) - _applied(cash_id=cash.pk)
            + _applied_ap(cash_id=cash.pk))
    return (-left if cash.is_paid_out else left) - money_refunded(cash)


def refresh_cash_available(cash, *, before_use: bool = False) -> Decimal:
    """What this cash still has to give, counting both sides of the house.

    **One function** (2026-09-22). There were two, with different formulas: this one
    ignored AP applications entirely, so a cash that had paid a vendor still reported the
    money as available. Both reviewers found it independently in the recheck-3 audit.

    An application carries its *document's* sign, and the cash its type's (``signed_amount``). On AR
    the two point the same way, so an application is subtracted. On AP they are opposed — a payable
    is positive and the payment out that settles it is money out — so an AP application is
    **added**, and available moves toward zero on both sides. What is stored is positive.
    """
    # Compare the row, not the instance: a caller may hold a copy loaded before this
    # application applied (reverse_application does), which read as false drift (Fable).
    cash.refresh_from_db(fields=['available', 'version', 'dt_modified', 'amount', 'type', 'fee_amount', 'metadata'])
    available = available_by_journal(cash)
    if _d(cash.available) != available:
        # After an application the recompute is meant to move available by its amount.
        # Before one (``before_use``: the application check) every earlier application has
        # already recomputed it, so a difference there is drift:
        # the stored number disagreed with the Pendings. Said out loud (Axiom 6) — three
        # wc_demo cash records sat at 0.00 for weeks with nothing noticing. "Found", not
        # "corrected": the correction commits with the caller's transaction or not at all.
        if before_use:
            logger.warning("cash %s available found at %s, the Pendings say %s",
                           cash.pk, _d(cash.available), available)
        cash.available = available
        cash.save(update_fields=['available', 'dt_modified', 'version'])
    return available


def _queued_net(cash) -> Decimal:
    """Applications of this cash written but not yet applied, in the cash's direction
    (AR − AP, the rule ``refresh_cash_available`` uses for what has applied)."""
    from apps.transactions.services.cash.cash_pending_receipt import (
        _applied as _applied_ap, _committed as _committed_ap)
    return ((_committed(cash_id=cash.pk) - _applied(cash_id=cash.pk))
            - (_committed_ap(cash_id=cash.pk) - _applied_ap(cash_id=cash.pk)))


def _check_application(cash, target, amount: Decimal, *,
                       target_applied: Optional[Decimal] = None,
                       cash_spent: Optional[Decimal] = None,
                       bound_cash: bool = True,
                       party_attr: str = 'customer_id',
                       party_label: str = 'customer') -> None:
    """What must be true for an application to be recorded. One check, both sides.

    **Balance, not buckets** — Bill, 2026-09-20: *"We care that things balance, not that
    they are in the perfect bucket."* The user decides how to apply their money. The only
    arithmetic limit is that they cannot apply money that does not exist, so the bound is
    on the **running total**, never on the sign of any single application. A negative
    application that unwinds part of an earlier one still balances, and is allowed; so is
    an odd split across documents. Neither is ours to refuse.

    This replaced a per-amount sign mandate, and on the AP side a flat "amount must be
    positive" that made a legitimate correction impossible to record.

    What is still refused, and why:

    - **zero** — there is nothing to record.
    - **a total beyond the document, or beyond the cash.** Past that point the books stop
      balancing: money is being applied that was never received.
    - **one party's money against another party's document.** Not a balance rule — it
      balances fine — but the relationship it publishes. WebClerk's promise is that each
      customer sees the details of *their* relationship; applying across parties puts
      someone else's paid invoice on their statement. A genuine shift between sister
      divisions listed as separate customers is documented as a negative application on
      one and a positive on the other, which balances and leaves both statements honest
      (Bill, 2026-09-20). That path exists only because the positive-amount mandate is gone.

    ``target`` is an invoice (AR) or a receipt (AP). The same cash can carry applications
    on both sides, and both spend it, so the cash's spend is counted here from both — in
    the cash's own direction, AR − AP, the rule ``refresh_cash_available`` uses
    (``cash_spent`` overrides it, in that direction, for pure tests). Before, the AR path
    counted AR only and so ignored AP spend, and the AP path added AR + AP, which is wrong
    whenever one cash carries both (defect B-5).

    The amount carries the **document's** sign — the convention the AP path has always
    had: a +100 payable takes a +60 application even though the 60 that settles it
    is money out, and ``paid``/``balance`` are derived from those applications. The document
    therefore carries the sign check and the cash bounds magnitude only.
    """
    from apps.transactions.services.ended import is_ended
    if amount == 0:
        raise ValueError("amount must not be zero: there is nothing to record")
    if bound_cash and not cash.holds_money and is_ended(cash):
        raise ValueError(f"cash {cash.pk} is {cash.status}, so it is worth nothing. Set its status back to released if the money "
                         f"did come, or record the payment again")
    if bound_cash and not cash.holds_money:
        raise ValueError(
            f"cash {cash.pk} holds no money yet ({cash.status or cash.purpose or 'new'}): a card "
            f"payment is applied when its charge completes")

    # Applied **and queued**: this check runs at creation, and a queued application is
    # money already spoken for. The appliers do not re-check (Rule 10).
    kind = target._meta.model_name
    is_ap = kind == 'receipt'
    if target_applied is None:
        target_applied = _committed(invoice_id=target.pk)

    # The document carries the sign. An application is in its document's convention — a
    # +100 invoice takes +60, a -40 credit memo takes -40 (which is why cash received
    # cannot settle a credit memo), and a +100 payable takes +60 even though what settles it
    # is money out.
    total = _d((target.totals or {}).get('total'))
    after = _d(target_applied) + amount
    if (_sign(after) not in (0, _sign(total))) or abs(after) > abs(total):
        raise ValueError(
            f"cannot apply {amount} to {kind} {target.pk}: that would put {after} against "
            f"a {kind} of {total}. {total - _d(target_applied)} of it is still open.")

    # **Available is the bound, not amount** (Bill, 2026-09-25). Available is recomputed
    # from the applied Pendings first (and stored, loudly, if it had drifted), then what is
    # already queued against this cash is set aside. The attempt must fit in what is left.
    # Size does not matter — 2.11 from 10.00 leaves 7.89 — exact balance does.
    # An AP application carries the payable's sign, opposed to the cash that settles it,
    # so in the cash's own direction it takes ``-amount``.
    # A credit transfer carries no money of its own (amount 0) and its two legs net to
    # zero, so there is no cash to bound — only the two documents.
    if bound_cash:
        cash_amount = _d(cash.signed_amount) - surcharge_in(cash)
        take = -amount if is_ap else amount
        if cash_spent is None:
            refresh_cash_available(cash, before_use=True)
            free = _d(cash.signed_available) - _queued_net(cash)
        else:                                        # pure tests pass what is spent
            free = cash_amount - _d(cash_spent)
        left = free - take
        if _sign(left) not in (0, _sign(cash_amount)) or abs(left) > abs(cash_amount):
            raise ValueError(
                f"cannot apply {amount} from cash {cash.pk}: it has {abs(free)} available "
                f"to apply (of {abs(cash_amount)} {'paid out' if cash.is_paid_out else 'received'}), and this asks "
                f"for {abs(amount)}{'' if _sign(take) in (0, _sign(cash_amount)) else ' the other way'}.")

    party = getattr(cash, party_attr, None)
    target_party = getattr(target, party_attr, None)
    if party and party != target_party:
        raise ValueError(
            f"cannot apply cash {cash.pk} ({party_label} {party}) to {kind} {target.pk} "
            f"({party_label} {target_party}): the {party_label}s differ. To move money "
            f"between them, record a negative application on one and a positive on the "
            f"other — the books balance and each statement stays its own.")


@transaction.atomic
def apply_cash_to_invoice(
    cash_id: int,
    invoice_id: int,
    amount,
    reason: str = '',
    contact_id: Optional[int] = None,
    acted_by: Optional[int] = None,
    gateway_event_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Create a Pending record for cash application.

    ``gateway_event_id`` names the gateway event this application answers (a card charge
    settling). Pending holds it unique, so a retried event cannot apply twice.

    The amount carries the invoice's sign: a positive amount pays an invoice, a negative amount
    settles a credit memo (with cash paid out). If the invoice is not
    locked, applies immediately; if locked, queues for celery.

    The one path for applying cash (Bill, 2026-11-02). A 2% early-payment discount is two Cash
    records: the money received (total − 2%) and the 2% (method 'discount', its own GL); a
    write-off, a dismissed small balance and an FX difference likewise. The user creates each
    and applies it here; nothing here makes one. The invoice total stays what was sold.

    Returns:
        {pending_id, state, amount, applied}
    """
    from apps.core.models.pending import Pending
    from apps.transactions.models import Invoice, Cash

    cash = Cash.objects.select_for_update().get(pk=cash_id)
    invoice = Invoice.objects.select_for_update().get(pk=invoice_id)
    amount = _d(amount)

    _check_application(cash, invoice, amount)
    from apps.accounts.services.cash_out_moves import check_move
    check_move(cash, invoice, amount)           # cash out posted elsewhere moves to receivables with it

    # A Cash whose method is an adjustment (a write-off, a discount, FX) settles the invoice
    # against a loss or gain account, not as money received (Bill, 2026-09-26: the $5 write-off
    # is its own payment, posted to bad debt). It is a person's decision and counts in
    # totals.adjusted — recorded as its kind, or it would read as received. A write-off is
    # never refused: no limit on bad debt, no clearing service — the user creates it and
    # applies it (Bill). Only a settlement discount answers to the company's discount policy.
    kind = cash.method if cash.method in ADJUSTMENT_METHODS else None
    if kind:
        if not acted_by:
            raise ValueError(f"A {kind.replace('-', ' ')} is a person's decision: name who made it.")
        if kind == 'discount':
            _check_policy(invoice, kind, _d(amount))

    changes = {
        'cash_id': cash_id,
        'invoice_id': invoice_id,
        'amount': float(amount),
        'reason': reason,
        'contact_id': contact_id,
        'acted_by': acted_by,       # names the person in the audit line (Fable)
        'state': 'pending',
        'dt_applied': None,
    }
    if kind:
        changes['kind'] = kind
    if gateway_event_id:
        changes['gateway_event_id'] = gateway_event_id

    # Creating the Pending record triggers try_apply() on save
    pending = Pending.objects.create(
        model_name='cash',
        record_id=str(cash_id),
        name=f'Cash #{cash_id} → Invoice #{invoice_id} ${amount}',
        purpose=CASH_PURPOSE,
        changes=changes,
    )

    applied = pending.is_processed()

    result = {
        'pending_id': pending.pk,
        'state': 'applied' if applied else 'pending',
        'amount': float(amount),
        'applied': applied,
    }
    return result


def apply_cash_pending(pending) -> bool:
    """Apply one cash application Pending record. Called from Pending.try_apply().

    Returns True on success, False if queued for celery.
    """
    from django.db import OperationalError
    from apps.transactions.models import Invoice, Cash

    changes = pending.changes if isinstance(pending.changes, dict) else {}
    cash_id = changes.get('cash_id')
    invoice_id = changes.get('invoice_id')
    amount = _d(changes.get('amount'))

    if not cash_id or not invoice_id or not amount:
        logger.warning("Pending %s: missing cash_id/invoice_id/amount", pending.pk)
        return False

    if pending.is_processed() or (changes or {}).get('state') == 'applied':
        return True                     # already applied — a retry records nothing twice

    try:
        with transaction.atomic():
            try:
                cash = Cash.objects.select_for_update(nowait=True).get(pk=cash_id)
                invoice = Invoice.objects.select_for_update(nowait=True).get(pk=invoice_id)
            except (Cash.DoesNotExist, Invoice.DoesNotExist) as e:
                logger.warning("Pending %s: record not found: %s", pending.pk, e)
                return False

            # A journalized invoice is locked against content edits, not against cash:
            # received/balance/cash_state are derived from applications.
            #
            # **Rule 10 (Bill, 2026-09-21): a Pending's sole purpose is to apply**, "regardless
            # of common sense". The check belongs at creation, where a person can still be
            # coached; here it only stranded records that the books had already counted on.
            # A value that ends up strange surfaces as cash_state 'over' for Alice and the user.

            changes['state'] = 'applied'
            changes['dt_applied'] = timezone.now().isoformat()
            pending.changes = changes
            pending.dt_processed = int(timezone.now().timestamp() * 1000)
            pending.save(update_fields=['changes', 'dt_processed', 'dt_modified', 'version'])

            from apps.accounts.services.cash_out_moves import move_for_application
            move_for_application(pending, cash, invoice)

            record_application_event(invoice, pending, changes, cash)
            refresh_invoice_cash(invoice)
            from apps.accounts.services.journalize import customer_of
            from apps.accounts.services.ledger_balance import lock_orgs, update_org_balances
            # Both customers' rows, in id order, before either is refreshed.
            lock_orgs({customer_of(cash), cash.vendor_id, invoice.customer_id})
            available = refresh_cash_available(cash)        # and, saved, its own customer's figures
            if invoice.customer_id and invoice.customer_id != customer_of(cash):
                update_org_balances(invoice.customer)       # the cash names nobody, or another
            note_application(pending, 'reversed' if changes.get('reverses') else 'applied',
                             cash, invoice)

            logger.info(
                "Applied cash pending %s: cash %s → invoice %s, $%s (available now $%s)",
                pending.pk, cash.pk, invoice.pk, amount, available,
            )
            return True

    except OperationalError:
        logger.debug("Pending %s: record locked, queued for celery", pending.pk)
        return False


@transaction.atomic
def unapply_cash_application(pending_id: int, reason: str = '', acted_by=None) -> Dict[str, Any]:
    """Undo an application by **writing a reversing application**, never by editing it.

    Bill, 2026-09-22: every apply, change, unapply and delete writes a new signed Pending.
    This used to set ``state='canceled'`` on the original, which made the record say
    something other than what happened: the money had moved, and the row denied it.

    An application that never applied is a different thing: nothing moved, so it is closed
    with its reason instead (``cash_door.close_queued``).

    Works for both sides — AP had no unapply at all.
    """
    from apps.core.models.pending import Pending
    from apps.transactions.models import Cash, Invoice, Receipt
    from apps.transactions.services.cash import cash_door

    pending = (Pending.objects.select_for_update()
               .get(pk=pending_id, purpose__in=cash_door.CASH_PURPOSES))
    changes = pending.changes if isinstance(pending.changes, dict) else {}

    if changes.get('reverses'):
        # Reversed again, it would put the money back by a record that no guard counts
        # (cash_door._applications and live read an application and its reversals, not theirs).
        raise ValueError(
            f"{pending_id} is the reversal of application {changes['reverses']}, not an application, so it is not "
            f"unapplied. To put the money back on the document, apply the cash to it again.")

    if (changes.get('kind') or '') in ADJUSTMENT_METHODS:
        raise ValueError(
            f"application {pending_id} is a {changes['kind']} adjustment, not money received. "
            f"To undo it, delete the adjustment cash record — that reverses it through the "
            f"same door and leaves the trail.")

    if changes.get('state') != 'applied':
        cash_door.close_queued(pending, reason or 'canceled', acted_by=acted_by)
        return {'pending_id': pending.pk, 'state': 'canceled', 'reversal_id': None}

    reversal = cash_door.reverse_application(pending, reason or 'unapplied', acted_by=acted_by)
    if reversal is None:
        raise ValueError(
            f"application {pending_id} has already been fully reversed; there is nothing "
            f"left to unapply.")

    from apps.core.services.balance_checker import log_balance_event
    log_balance_event(reversal, True, event='unapply')

    target_key = cash_door._target_key(pending.purpose)
    result = {'pending_id': pending.pk, 'state': 'reversed',
              'reversal_id': reversal.pk,
              'amount': reversal.changes['amount']}
    cash = Cash.objects.filter(pk=changes.get('cash_id')).first()
    if cash:
        result['cash_available'] = float(refresh_cash_available(cash))
    if target_key == 'invoice_id':
        invoice = Invoice.objects.filter(pk=changes.get('invoice_id')).first()
        if invoice:
            result['invoice'] = refresh_invoice_cash(invoice)
    else:
        receipt = Receipt.objects.filter(pk=changes.get('receipt_id')).first()
        if receipt:
            from apps.transactions.services.cash.cash_pending_receipt import refresh_receipt_paid
            result['receipt'] = refresh_receipt_paid(receipt)
    return result


@transaction.atomic
def transfer_credit(actor, credit_invoice_id: int, invoice_id: int, amount, reason: str = '') -> Dict[str, Any]:
    """Use a credit memo's credit on another invoice of the same customer.

    A non-bank cash record (method credit-transfer, amount 0) carries two
    applications: −amount to the credit memo, +amount to the invoice. The record is saved
    through the door as ``actor``, and both applications name that person (L2b-008).
    """
    from apps.core.services.save import save_record
    from apps.transactions.models import Invoice

    amount = abs(_d(amount))
    memo = Invoice.objects.select_for_update().get(pk=credit_invoice_id)
    invoice = Invoice.objects.select_for_update().get(pk=invoice_id)
    if memo.customer_id != invoice.customer_id:
        raise ValueError("credit can only move between invoices of the same customer")

    transfer = save_record(actor, {
        'model_name': 'cash', 'type': 'cash-in', 'amount': '0', 'status': 'complete', 'customer': memo.customer_id,
        'reference_number': f'CREDIT-{memo.pk}-{invoice.pk}',
    }, server_set={'method': 'credit-transfer', 'metadata': {
        'type': 'credit-transfer', 'reason': reason, 'credit_invoice_id': memo.pk, 'invoice_id': invoice.pk}}).obj
    out = _apply_now(transfer, memo, -amount, reason, actor.user_id)
    into = _apply_now(transfer, invoice, amount, reason, actor.user_id)
    return {'cash_id': transfer.pk, 'applications': [out, into]}


def _apply_now(cash, invoice, amount: Decimal, reason: str, acted_by) -> int:
    """One leg of a transfer, applied through the same door as everything else.

    This used to write a Pending already marked ``applied``, which is the one thing no
    caller may do: it is the applier's word that the money moved. Now it creates the
    application and lets ``try_apply`` do it, inside the transfer's transaction — the rows
    are already locked by this transaction, so the applier's ``nowait`` lock is free. If a
    leg does not apply, this raises and both legs roll back.
    """
    from apps.core.models.pending import Pending

    # The document bound, as everywhere else. The cash bound is skipped: a credit transfer
    # carries amount 0 and its two legs net to zero by construction.
    _check_application(cash, invoice, amount, bound_cash=False)

    pending = Pending.objects.create(
        model_name='cash', record_id=str(cash.pk), purpose=CASH_PURPOSE,
        name=f'Cash #{cash.pk} → Invoice #{invoice.pk} ${amount}',
        changes={'cash_id': cash.pk, 'invoice_id': invoice.pk, 'amount': float(amount),
                 'reason': reason, 'acted_by': acted_by, 'kind': 'credit-transfer',
                 'state': 'pending', 'dt_applied': None},
    )
    pending.refresh_from_db()
    if not pending.is_processed():
        raise ValueError(
            f"the credit transfer to invoice {invoice.pk} could not be applied, so none of "
            f"it was. The invoice or the credit memo is locked by another write; try again.")
    return pending.pk


def drain_queued_cash(limit: int = 200) -> Dict[str, int]:
    """Retry cash applications that queued (a row was locked) — AR and AP, oldest first.

    Nothing drained cash before (Fable fix #8): the inventory dispatcher selects inventory
    only, and apply_pending_for_invoice runs for one invoice when someone asks. Scheduled
    every minute (support/scheduler/registry.py).

    One transaction per row (Fable): a failing row is logged and counted and the rest still
    land. Each row is locked (skip_locked: a row another worker holds is left for it) and
    re-read as unprocessed under the lock, so a row applied concurrently is never applied
    twice. An orphan (its cash or document gone) is skipped — balance_checker reports it as
    pending.orphan; retrying it every minute would only crowd the queue.
    """
    from django.db import transaction as db_transaction
    from apps.core.models.pending import Pending
    from apps.transactions.models import Cash, Invoice, Receipt
    applied = queued = failed = orphans = 0
    ids = list(Pending.objects.filter(purpose__in=('cash-application', 'cash-application-receipt'),
                                      dt_processed=0, changes__state='pending')
               .order_by('pk').values_list('pk', flat=True)[:limit])
    for pk in ids:
        try:
            with db_transaction.atomic():
                p = (Pending.objects.select_for_update(skip_locked=True)
                     .filter(pk=pk, dt_processed=0).first())
                if p is None:
                    continue                      # applied meanwhile, or held by another worker
                c = p.changes or {}
                doc_model, doc_key = ((Receipt, 'receipt_id') if p.purpose == 'cash-application-receipt'
                                      else (Invoice, 'invoice_id'))
                if not (Cash.objects.filter(pk=c.get('cash_id')).exists()
                        and doc_model.objects.filter(pk=c.get(doc_key)).exists()):
                    orphans += 1
                    continue
                if p.try_apply():
                    applied += 1
                else:
                    queued += 1
        except Exception:
            failed += 1
            logger.error("[cash drain] pending %s failed to apply", pk, exc_info=True)
    if applied or queued or failed or orphans:
        logger.info("[cash drain] applied %s, still queued %s, failed %s, orphans skipped %s",
                    applied, queued, failed, orphans)
    return {'applied': applied, 'queued': queued, 'failed': failed, 'orphans': orphans}


@transaction.atomic
def apply_pending_for_invoice(invoice_id: int) -> Dict[str, Any]:
    """Apply all pending cash records for an invoice after unlock.

    Returns:
        {applied_count, still_pending}
    """
    from apps.core.models.pending import Pending
    from apps.transactions.models import Invoice

    invoice = Invoice.objects.select_for_update().get(pk=invoice_id)

    pendings = (
        Pending.objects
        .filter(purpose=CASH_PURPOSE, dt_processed=0)
        .filter(changes__invoice_id=invoice_id)
        .select_for_update()
        .order_by('dt_created')
    )

    applied_count = 0
    for p in pendings:
        if apply_cash_pending(p):
            applied_count += 1
            invoice.refresh_from_db()

    still_pending = (
        Pending.objects
        .filter(purpose=CASH_PURPOSE, dt_processed=0)
        .filter(changes__invoice_id=invoice_id)
        .count()
    )

    return {
        'applied_count': applied_count,
        'still_pending': still_pending,
    }


def get_pending_for_invoice(invoice_id: int) -> Dict[str, Any]:
    """Return all cash pending records for an invoice.

    Returns:
        {invoice_id, pending: [{id, cash_id, amount, state, reason, dt_created}]}
    """
    from apps.core.models.pending import Pending

    rows = (
        Pending.objects
        .filter(purpose=CASH_PURPOSE)
        .filter(changes__invoice_id=invoice_id)
        .order_by('-dt_created')
        .values('id', 'changes', 'dt_created', 'dt_processed')
    )

    return {
        'invoice_id': invoice_id,
        'pending': [
            {
                'id': r['id'],
                'cash_id': r['changes'].get('cash_id'),
                'amount': r['changes'].get('amount'),
                'state': r['changes'].get('state', 'pending'),
                'reason': r['changes'].get('reason', ''),
                'dt_created': r['dt_created'],
                'dt_processed': r['dt_processed'],
            }
            for r in rows
        ],
    }


__all__ = [
    'apply_cash_to_invoice',
    'apply_cash_pending',
    'unapply_cash_application',
    'transfer_credit',
    'refresh_invoice_cash',
    'refresh_cash_available',
    'cash_state',
    'apply_pending_for_invoice',
    'get_pending_for_invoice',
    'CASH_PURPOSE',
]
