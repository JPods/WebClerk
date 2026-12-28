"""The cash commands — pay, refund, receive (Bill, 2026-09-24; plan §11.6, §13).

    POST /wcapi/cash/                        {purpose: "connection-payservice", invoice_id, method, …}
                                             — everything but the money, for its id
    POST /wcapi/cash/<id>/pay/               charge it: {payment_method_token}
    POST /wcapi/cash/<id>/refund/            refund it: {amount_cents?}
    POST /wcapi/cash/<id>/settle_refund/     what the processor shows of a refund with no clear answer
    POST /wcapi/cash/_receive/<provider>/    the gateway tells us how a charge ended

Each runs through ``verbs.run_command``: code before → user before → this base → code
after → user after, on the Cash locked. The money rule (§5): only these bases move money,
and only through the cash door, once.

- **Pay** claims the empty Cash (purpose "payment", status processing) and commits; the
  gateway is called after the commit, so a refused pay never charges a card, and a card is
  never charged against a Cash that does not exist. A Cash already claimed is refused, so
  a double-click cannot charge twice (Bill: create the record for its id).
- **The outcome** is recorded in two commits, so nothing the gateway did can be lost: its
  answer (its reference, the last four, its authorization code) is stamped first; then
  ``record_outcome`` settles — the status moves from processing to completed under the row lock and the cash door applies
  the Cash to its invoice, once, the Pending carrying the gateway event id, which Pending
  holds unique (Bill: a completed charge applies itself). If settling fails, the stamped
  Cash waits for the webhook, which settles it the same way; a charge whose answer never
  came is found by its order reference, ``wc3-<cash id>``.
- **Refund** calls the gateway after the commit and records what it refunded in its own
  commit — from then the money is spent (it never becomes available again) — and then
  reverses applications through the cash door for whatever of it was applied, newest
  first (Bill: a refund reverses). A reversal that fails is finished by the next refund.
"""
from __future__ import annotations

import logging
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, Optional

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.core.services.door import Refused

logger = logging.getLogger(__name__)

#: A Cash saved for its id at the start of a payment through a gateway Connection, fully
#: populated except the money (Bill, 2026-09-26; plan §13a). pay holds the payment values in
#: metadata.payservice; on success they move into amount/fee and the Cash becomes 'payment';
#: on a decline they stay as evidence and amount stays 0. (An unused one is a candidate for
#: Alice's weekly scrub; that sweep is not built yet.)
PAYSERVICE = 'connection-payservice'
PAYMENT = 'payment'        # a Cash a pay has claimed
PROVIDERS = ('spreedly',)  # known gateways; Stripe and PayPal checks are to be written


def _d(value) -> Decimal:
    return Decimal(str(value or 0))


def _cents(amount) -> int:
    return int((_d(amount) * 100).to_integral_value())


class CannotCharge(Exception):
    """The gateway's keys are missing or cannot be used: nothing can be sent, so nothing is charged."""


NO_KEYS = ("Card payments are not set up: the payment gateway's keys must be entered, with Workflow > Keys on its "
           'Connection. Nothing was sent to the gateway.')
NONE_IN_USE = ('Card payments are not set up: no Spreedly Connection is in use. Enter its keys with Workflow > Keys '
               'on the Spreedly Connection, then set its status to active. Nothing was sent to the gateway.')
SEVERAL_IN_USE = ('Card payments are off: more than one Spreedly Connection is active, and WebClerk does not choose '
                  'between them. Set all but one to paused. Nothing was sent to the gateway.')


def why_not(e) -> str:
    """What a person is told when cards cannot be taken: the one place the words are chosen, for the pay
    and for the card form (gateway_config). Never the exception's own text, which may name a key's setting."""
    from apps.transactions.services.cash import spreedly_gateway as sg
    return {sg.NoneInUse: NONE_IN_USE, sg.SeveralInUse: SEVERAL_IN_USE}.get(type(e), NO_KEYS)


def _gateway():
    """The Spreedly Connection is found directly: no Setting names it (Bill, 2026-12-27, Q748)."""
    from apps.sync.services.connections import ConnectionUnavailable
    from apps.transactions.services.cash import spreedly_gateway as sg
    try:
        return sg.SpreedlyService.from_connection()
    except (sg.NotSetUp, ConnectionUnavailable) as e:
        logger.error('Card payments are off: %s', e)
        raise CannotCharge(why_not(e)) from e


def _seen(event_id: Optional[str]) -> bool:
    from apps.core.models.pending import Pending
    return bool(event_id) and Pending.objects.filter(
        changes__gateway_event_id=event_id).exists()


# ── pay ───────────────────────────────────────────────────────────────

def pay(ctx) -> Dict[str, Any]:
    cash = ctx.obj
    token = ctx.data.get('payment_method_token')
    if token in (None, ''):
        raise Refused(400, 'payment_method_token_required',
                      'A card payment needs the payment_method_token from the card form.')
    if not isinstance(token, str) or not token.strip():
        raise Refused(400, 'payment_method_token_invalid',
                      'payment_method_token is the text the card form gives back for the card: send that text as it is, '
                      'not a number, a list or an object. Enter the card again to get a new one. Nothing was charged.')
    if ctx.data.get('method') not in (None, '', 'card'):
        raise Refused(400, 'pay_method_is_card',
                      'A payment through the card form is a card payment: the pay sets the method itself. Send it '
                      'without a method; a check, cash or a transfer is recorded with Add cash. Nothing was charged.',
                      {'method': 'card'})
    if cash.purpose != PAYSERVICE or cash.status not in (None, '', 'new', 'pending') or cash.gateway_transaction_id:
        raise Refused(409, 'cash_not_payservice',
                      f'Cash {cash.pk} is already {cash.status or cash.purpose}; a new payment '
                      f'starts with a new naked Cash (POST /wcapi/cash/ '
                      f'{{"purpose": "{PAYSERVICE}"}}).',
                      {'id': cash.pk, 'status': cash.status, 'purpose': cash.purpose})
    # The naked Cash is filled here, under its lock: what it pays comes with the pay (Bill 09-26).
    invoice_id = ctx.data.get('invoice_id') or cash.invoice_id
    if not invoice_id:
        raise Refused(400, 'invoice_required',
                      f'Say which invoice this pays: {{"invoice_id": n, "amount": x, '
                      f'"payment_method_token": "…"}}.')

    from apps.transactions.models import Invoice
    from apps.transactions.services.pricing.dual_pricing import compute_cash_amount
    if ctx.actor.is_guarded:
        # The naked save named no invoice, so its write-scope check could not see one: the
        # person must be able to see the invoice they pay (a rep, another rep's customer).
        from apps.core.services.record_serialize import visible_queryset
        if not visible_queryset('invoice', actor=ctx.actor)[1].filter(pk=invoice_id).exists():
            raise Refused(404, 'not_found', f'Invoice {invoice_id} not found', {'invoice_id': invoice_id})
    invoice = Invoice.objects.select_for_update().filter(pk=invoice_id).first()
    if invoice is None:
        raise Refused(404, 'not_found', f'Invoice {invoice_id} not found', {'invoice_id': invoice_id})
    cash.invoice_id = invoice.pk
    cash.customer_id = cash.customer_id or invoice.customer_id
    cash.method = 'card'        # the server's word, whatever the Cash was saved with: the surcharge follows it (Q771)
    amount = _d(ctx.data.get('amount')).quantize(Decimal('0.01'))
    balance = _d((invoice.totals or {}).get('balance'))
    if amount <= 0:
        raise Refused(400, 'amount_required', 'A payment needs an amount above zero.')
    if amount > balance:
        raise Refused(400, 'amount_exceeds_balance',
                      f'Invoice {invoice.pk} has {balance} to pay; {amount} was asked. Nothing '
                      f'was charged.', {'balance': float(balance), 'amount': float(amount)})

    try:
        _gateway()                       # before anything is marked processing
    except CannotCharge as e:
        raise Refused(503, 'card_payments_unavailable', str(e))

    # A card surcharge (dual pricing) is the same share of this payment as of the whole
    # invoice; the invoice is paid the amount, the surcharge is the fee.
    pricing = compute_cash_amount(invoice.totals or {}, cash.method or '')
    surcharge = _d(pricing['surcharge'])
    cash_total = _d(pricing['amount']) - surcharge
    fee = ((surcharge * amount / cash_total).quantize(Decimal('0.01'))
           if surcharge > 0 and cash_total > 0 else Decimal('0'))
    charge = amount + fee

    meta = cash.metadata if isinstance(cash.metadata, dict) else {}
    if fee > 0:
        meta.setdefault('processing_fees', []).append({
            'type': 'dual-pricing-surcharge', 'rate': pricing['card_rate'],
            'amount': float(fee), 'base_total': float(amount)})
    # The payment values wait in metadata.payservice until the gateway says yes (Bill,
    # 2026-09-26): a crash or a decline leaves amount/fee empty, so nothing reads as money.
    meta['payservice'] = {'amount': float(amount), 'fee': float(fee), 'charge': float(charge),
                          'requested_at': timezone.now().isoformat(), 'by': ctx.user_id}
    cash.metadata = meta
    cash.status = 'processing'
    cash.gateway = 'spreedly'
    cash.contact_id = cash.contact_id or ctx.user_id
    cash.add_audit_entry('pay_requested', {'amount_cents': _cents(charge), 'fee': float(fee),
                                           'by': ctx.user_id})
    cash.save()

    cash_id = cash.pk
    answer = {'id': cash_id, 'status': 'processing', 'amount': float(amount),
              'surcharge': float(fee), 'charged': float(charge),
              'is_cash_price': pricing['is_cash_price']}

    def charge():
        # What the processor said, as the pay's own word: the payer is told why a card was
        # declined though their role does not view the Cash's gateway_response (which does not
        # keep the sentence either).
        answer['message'] = charge_card(cash_id, token)

    transaction.on_commit(charge)
    return answer


def charge_card(cash_id: int, token: str) -> str:
    """After the commit: ask the gateway to charge; stamp its answer; then settle. Returns what
    the processor said of the charge ('' when it did not answer)."""
    from apps.transactions.models import Cash
    from apps.transactions.services.cash.spreedly_gateway import SpreedlyError, outcome
    cash = Cash.objects.get(pk=cash_id)
    try:
        gateway = _gateway()
    except CannotCharge as e:                            # the keys went between the pay and now
        record_outcome(cash_id, state='failed', txn={'message': str(e)})
        return str(e)
    try:
        result = gateway.purchase(token, _cents(_held(cash)['charge']), order_id=f'wc3-{cash_id}')
    except SpreedlyError as e:
        if e.refused:                                    # the gateway said no
            logger.warning('Cash %s: the gateway declined the charge: %s', cash_id, e)
            record_outcome(cash_id, state='failed', txn={'message': str(e)})
            return str(e)[:300]
        _note(cash_id, 'gateway_unanswered', {'message': str(e)})    # it may have charged: the webhook says
        return ''
    except Exception as e:  # noqa: BLE001 — a timeout: the charge may have gone through
        _note(cash_id, 'gateway_unanswered', {'message': f'{type(e).__name__}: {e}'})
        return ''

    txn = result.get('transaction', {})
    _stamp(cash_id, txn)
    said = outcome(txn)
    if said == 'unknown':                                # neither done nor declined: it stays processing
        _note(cash_id, 'gateway_unanswered', {'state': str(txn.get('state') or '')})
        return ''
    try:
        record_outcome(cash_id, state=said, txn=txn)
    except Exception as e:  # noqa: BLE001 — stamped; the webhook settles it
        logger.exception('Cash %s: charged, not yet settled', cash_id)
        _note(cash_id, 'settle_failed', {'message': f'{type(e).__name__}: {e}'})
    return str(txn.get('message') or '')[:300]


@transaction.atomic
def _note(cash_id: int, action: str, details: Dict[str, Any]) -> None:
    from apps.transactions.models import Cash
    cash = Cash.objects.select_for_update().get(pk=cash_id)
    cash.add_audit_entry(action, details)
    cash.save(update_fields=['metadata', 'version', 'dt_modified'])


def _stamp_fields(cash, txn: Dict[str, Any]) -> None:
    from apps.transactions.services.cash.spreedly_gateway import authorization_code
    if txn.get('token'):
        cash.gateway_transaction_id = txn['token']
    if txn.get('gateway_transaction_id'):
        cash.gateway_payment_intent_id = txn['gateway_transaction_id']
    pm = txn.get('payment_method') or {}
    if pm:
        refs = cash.refs if isinstance(cash.refs, dict) else {}
        # Of the card, the last four digits and nothing else (Bill, 2026-12-27, Q768 and Q774); beside them the
        # charge's authorization code, when the gateway gave one (Q778).
        refs['card'] = {'last4': pm.get('last_four_digits', '')}
        auth_code = authorization_code(txn)
        if auth_code:
            refs['card']['auth_code'] = auth_code
        cash.refs = refs


@transaction.atomic
def _stamp(cash_id: int, txn: Dict[str, Any]) -> None:
    """The gateway's answer, kept before anything else is tried: its token is how the
    webhook finds this Cash if settling fails."""
    from apps.transactions.models import Cash
    cash = Cash.objects.select_for_update().get(pk=cash_id)
    _stamp_fields(cash, txn)
    cash.add_audit_entry('gateway_answered', {'succeeded': bool(txn.get('succeeded'))})
    cash.save()


def _held(cash) -> Dict[str, Any]:
    """The payment values held on a connection-payservice Cash until the gateway answers."""
    meta = cash.metadata if isinstance(cash.metadata, dict) else {}
    return meta.get('payservice') or {}


# ── the outcome of a charge ───────────────────────────────────────────

@transaction.atomic
def record_outcome(cash_id: int, *, state: str, txn: Dict[str, Any]) -> Optional[str]:
    """How a charge ended, from its own answer or from the gateway's webhook — the one
    place a card payment moves money. Returns what happened, or None if it was already
    recorded. A failure rolls everything back, to be settled again by the next arrival."""
    from apps.core.models.pending import Pending
    from apps.transactions.models import Cash
    from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice

    cash = Cash.objects.select_for_update().get(pk=cash_id)
    event_id = txn.get('token') or cash.gateway_transaction_id or f'cash-{cash.pk}'
    if cash.status in ('complete', REFUND_UNKNOWN):
        return None                                  # already settled: a retry changes nothing
    seen = Pending.objects.filter(changes__gateway_event_id=event_id).first()
    if seen is not None:
        if str((seen.changes or {}).get('cash_id')) != str(cash.pk):
            raise ValueError(f'gateway event {event_id} already moved money for cash '
                             f'{(seen.changes or {}).get("cash_id")}, not cash {cash.pk}')
        return None

    _stamp_fields(cash, txn)
    if state != 'succeeded':
        if cash.status == 'failed':
            return None
        cash.status = 'failed'
        cash.gateway_response = {'succeeded': False, 'state': state,
                                 'message': txn.get('message', '')}
        cash.add_audit_entry('gateway_failed', {'state': state})
        cash.save()
        return 'failed'

    # The held values move into their places now that the gateway has said yes.
    # A card Cash claimed before metadata.payservice existed carries its amount already (Fable:
    # one in flight across the deploy must not settle as 0).
    held = _held(cash) or {'charge': cash.amount, 'fee': cash.fee_amount}
    cash.amount = _d(held.get('charge'))
    cash.fee_amount = _d(held.get('fee'))
    cash.purpose = PAYMENT
    cash.status = 'complete'
    cash.dt_processed = timezone.now()
    # The money arrived: nothing could apply while it was processing (holds_money was
    # false), so all of it is available. Left at 0, every card payment read as drift (Fable).
    cash.available = _d(cash.amount)
    cash.gateway_response = {'succeeded': True, 'spreedly_token': event_id,
                             'gateway_transaction_id': txn.get('gateway_transaction_id', ''),
                             'message': txn.get('message', '')}
    cash.add_audit_entry('gateway_completed', {'amount_cents': _cents(cash.amount)})
    cash.save()

    applied = _d(cash.amount) - _d(cash.fee_amount)   # the surcharge is not the invoice's
    if cash.invoice_id and applied > 0:
        apply_cash_to_invoice(cash.pk, cash.invoice_id, applied, reason='card payment',
                              contact_id=cash.contact_id, gateway_event_id=event_id)
    return 'complete'


# ── refund ────────────────────────────────────────────────────────────

def _refunds(cash) -> list:
    meta = cash.metadata if isinstance(cash.metadata, dict) else {}
    return list(meta.get('refunds') or [])


def refund(ctx) -> Dict[str, Any]:
    cash = ctx.obj
    for owed in [r for r in _refunds(cash) if not r.get('reversed')]:
        reverse_refund(cash.pk, owed['event_id'], acted_by=ctx.user_id)   # finish what failed
    cash.refresh_from_db()
    asked_before = _refund_asked(cash)
    if asked_before:
        raise Refused(409, 'refund_unsettled',
                      f"A refund of {asked_before['amount_cents'] / 100:.2f} of cash {cash.pk} was asked and its outcome is "
                      f'not known: the money may already have gone back. Look up the charge {cash.gateway_transaction_id} '
                      f'with the card processor, then record what it shows with Workflow > Settle refund (accounting or an '
                      f'admin). Nothing was sent.', {'id': cash.pk, 'status': cash.status})
    if cash.status not in ('complete', 'partially-refunded') or not cash.gateway_transaction_id:
        raise Refused(409, 'cash_not_refundable',
                      f'Cash {cash.pk} is {cash.status or "not charged"}; only a completed card '
                      f'payment can be refunded.', {'id': cash.pk, 'status': cash.status})
    left = _cents(cash.amount) - sum(int(r.get('amount_cents') or 0) for r in _refunds(cash))
    asked = ctx.data.get('amount_cents')
    cents = left if asked in (None, '') else int(asked)
    if cents <= 0 or cents > left:
        raise Refused(400, 'refund_amount',
                      f'Cash {cash.pk} has {left / 100:.2f} left to refund; {cents / 100:.2f} '
                      f'was asked.', {'left_cents': left, 'asked_cents': cents})

    cash.add_audit_entry('refund_requested', {'amount_cents': cents, 'by': ctx.user_id})
    # Written before the gateway is asked and taken off by its answer, so a second click, a time-out or a
    # crash in between leaves the Cash saying that a refund is out (Bill, 2026-12-28, Q789).
    cash.metadata['refund_asked'] = {'amount_cents': cents, 'by': ctx.user_id, 'dt': timezone.now().isoformat()}
    cash.save(update_fields=['metadata', 'version', 'dt_modified'])
    cash_id, user_id = cash.pk, ctx.user_id
    answer = {'id': cash_id, 'refund_cents': cents, 'message': ''}
    transaction.on_commit(lambda: answer.update(message=refund_card(cash_id, cents, user_id)))
    return answer


#: The status of a Cash with a refund whose outcome nobody knows: its money stands as it was until a person says.
REFUND_UNKNOWN = 'refund-unknown'


def _refund_asked(cash) -> Optional[Dict[str, Any]]:
    """The refund the gateway was asked for and whose outcome is not recorded, or None."""
    meta = cash.metadata if isinstance(cash.metadata, dict) else {}
    return meta.get('refund_asked') or None


@transaction.atomic
def _refund_failed(cash_id: int, cents: int, message: str) -> None:
    """The gateway said no, or was never asked: nothing was refunded, and another refund may be tried."""
    from apps.transactions.models import Cash
    cash = Cash.objects.select_for_update().get(pk=cash_id)
    cash.metadata = {k: v for k, v in (cash.metadata or {}).items() if k != 'refund_asked'}
    cash.add_audit_entry('refund_failed', {'amount_cents': cents, 'message': message})
    cash.save(update_fields=['metadata', 'version', 'dt_modified'])


@transaction.atomic
def _refund_unknown(cash_id: int, cents: int, why: str, acted_by: Optional[int]) -> str:
    """The processor may or may not have refunded (L2b-047): the Cash says so where a person reads it,
    its comments, and nothing on it or its documents is changed. Returns the same words."""
    from apps.core.services.comment_stamp import append_comment
    from apps.transactions.models import Cash
    cash = Cash.objects.select_for_update().get(pk=cash_id)
    message = (f'The outcome of the refund of {cents / 100:.2f} is unknown: the card processor gave no clear '
               f'answer, so the money may already have gone back to the customer. Look up the charge '
               f'{cash.gateway_transaction_id} with the processor and record what it shows with Workflow > Settle '
               f'refund; until then no other refund of this Cash is sent. Its money and its invoice were not changed.')
    cash.status = 'refund-unknown'
    cash.add_audit_entry('refund_unknown', {'amount_cents': cents, 'message': why, 'by': acted_by})
    append_comment(cash, 'process', message, user=acted_by, source='cash~refund')
    cash.save(update_fields=['status', 'metadata', 'comments', 'version', 'dt_modified'])
    return message


def refund_card(cash_id: int, cents: int, acted_by: Optional[int]) -> str:
    """After the commit: ask the gateway to refund; record what it refunded; reverse. Returns what the
    person who asked is told: '' for a refund that was made."""
    from apps.transactions.models import Cash
    from apps.transactions.services.cash.spreedly_gateway import SpreedlyError, outcome
    cash = Cash.objects.get(pk=cash_id)
    full = not _refunds(cash) and cents == _cents(cash.amount)
    try:
        gateway = _gateway()
    except CannotCharge as e:                            # nothing was sent
        _refund_failed(cash_id, cents, str(e))
        return str(e)
    try:
        result = gateway.refund(cash.gateway_transaction_id, cents, full=full)
    except SpreedlyError as e:
        if e.refused:                                    # the gateway said no
            _refund_failed(cash_id, cents, str(e))
            return f'The card processor refused the refund: {e}'[:300]
        return _refund_unknown(cash_id, cents, str(e), acted_by)
    except Exception as e:  # noqa: BLE001 — no answer: it may have refunded
        return _refund_unknown(cash_id, cents, f'{type(e).__name__}: {e}', acted_by)
    txn = result.get('transaction', {})
    said = outcome(txn)
    if said == 'unknown':
        return _refund_unknown(cash_id, cents, f"state {txn.get('state') or 'none'}: {txn.get('message', '')}", acted_by)
    if said == 'failed':
        _refund_failed(cash_id, cents, txn.get('message', ''))
        return f"The card processor did not refund it: {txn.get('message', '')}"[:300]
    event_id = txn.get('token') or f'refund-{cash_id}-{timezone.now().timestamp()}'
    record_refund(cash_id, cents, event_id=event_id, acted_by=acted_by)
    try:
        reverse_refund(cash_id, event_id, acted_by=acted_by)
    except Exception as e:  # noqa: BLE001 — recorded; the next refund finishes it
        logger.exception('Cash %s: refund %s recorded, not yet reversed', cash_id, event_id)
        _note(cash_id, 'refund_reversal_pending', {'message': f'{type(e).__name__}: {e}'})
    return ''


@transaction.atomic
def record_refund(cash_id: int, cents: int, *, event_id: str,
                  acted_by: Optional[int] = None) -> Optional[str]:
    """What the gateway refunded, kept first: from here the money is spent, and no refund is out."""
    from apps.transactions.models import Cash
    from apps.transactions.services.cash.cash_pending import refresh_cash_available

    cash = Cash.objects.select_for_update().get(pk=cash_id)
    refunds = _refunds(cash)
    if any(r.get('event_id') == event_id for r in refunds):
        return None                                  # this refund is already recorded
    refunds.append({'event_id': event_id, 'amount_cents': cents, 'reversed': False,
                    'dt': timezone.now().isoformat(), 'by': acted_by})
    total = sum(int(r['amount_cents']) for r in refunds)
    cash.metadata = {**(cash.metadata or {}), 'refunds': refunds}
    cash.metadata.pop('refund_asked', None)
    cash.status = 'refunded' if total >= _cents(cash.amount) else 'partially-refunded'
    cash.add_audit_entry('gateway_refund', {'amount_cents': cents})
    cash.save()
    refresh_cash_available(cash)
    return cash.status


@transaction.atomic
def reverse_refund(cash_id: int, event_id: str, *, acted_by: Optional[int] = None) -> Decimal:
    """Take a recorded refund off the documents it was applied to. Money the Cash still
    held unapplied is refunded first; only the rest was on a document. Returns what was
    reversed."""
    from apps.transactions.models import Cash
    from apps.transactions.services.cash import cash_door
    from apps.transactions.services.cash.cash_pending import (_applied,
                                                              refresh_cash_available)
    from apps.transactions.services.cash.cash_pending_receipt import _applied as _applied_ap

    cash = Cash.objects.select_for_update().get(pk=cash_id)
    refunds = _refunds(cash)
    entry = next((r for r in refunds if r.get('event_id') == event_id), None)
    if entry is None or entry.get('reversed'):
        return Decimal('0')
    other = sum(int(r.get('amount_cents') or 0) for r in refunds
                if r is not entry) / Decimal(100)
    unapplied = (_d(cash.amount) - _applied(cash_id=cash.pk) + _applied_ap(cash_id=cash.pk)
                 - other)
    left = _d(entry['amount_cents']) / 100 - max(unapplied, Decimal('0'))
    reversed_total = Decimal('0')
    for n, application in enumerate(reversed(cash_door._applications(cash_id=cash.pk))):
        if left <= 0:
            break
        live = cash_door.live(application)
        if live <= 0:
            continue
        take = min(live, left)
        cash_door.reverse_application(application, 'card refund', acted_by=acted_by,
                                      amount=-take, gateway_event_id=f'{event_id}:{n}')
        left -= take
        reversed_total += take
    if left > 0:
        raise cash_door.CashDoorError(
            f'refund {event_id} of cash {cash.pk}: {left} is neither unapplied nor on a '
            f'document — the cash was over-refunded')

    cash.refresh_from_db()
    refunds = _refunds(cash)
    for r in refunds:
        if r.get('event_id') == event_id:
            r['reversed'] = True
    cash.metadata = {**(cash.metadata or {}), 'refunds': refunds}
    cash.save(update_fields=['metadata', 'version', 'dt_modified'])
    refresh_cash_available(cash)
    return reversed_total


# ── settle_refund: what a person found out ────────────────────────────

#: How long the gateway may still be answering (30 seconds for a void, then 30 for a credit, and to spare).
STILL_ASKING_SECONDS = 180


def settle_refund(ctx) -> Dict[str, Any]:
    """A person records what the processor shows of a refund whose outcome was unknown (Bill, 2026-12-28, Q789):
    {"outcome": "refunded" | "not-refunded", "reference"?: "…"}. Refunded: the refund is recorded and taken off the
    documents, as the gateway's own answer would. Not refunded: the Cash is as it was, and another refund may be tried."""
    from apps.transactions.services.cash.cash_door import CashDoorError
    cash, asked = ctx.obj, _refund_asked(ctx.obj)
    said = ctx.data.get('outcome')
    if asked is None:
        raise Refused(409, 'no_refund_to_settle', f'Cash {cash.pk} has no refund whose outcome is unknown.', cash.pk)
    if said not in ('refunded', 'not-refunded'):
        raise Refused(400, 'outcome_required',
                      'Say what the card processor shows for this refund: {"outcome": "refunded"} or '
                      '{"outcome": "not-refunded"}.', {'outcomes': ['refunded', 'not-refunded']})
    age = (timezone.now() - datetime.fromisoformat(asked['dt'])).total_seconds()
    if cash.status != REFUND_UNKNOWN and age < STILL_ASKING_SECONDS:
        raise Refused(409, 'refund_in_progress',
                      f'The card processor is still being asked for this refund. Look at cash {cash.pk} again in a few '
                      f'minutes, and settle it then if its outcome is still unknown.', cash.pk)
    cents, reference = int(asked['amount_cents']), str(ctx.data.get('reference') or '').strip()[:100]
    shown = f' Its reference there: {reference}.' if reference else ''
    if said == 'refunded':
        event_id = f"settled-{cash.pk}-{asked['dt']}"
        record_refund(cash.pk, cents, event_id=event_id, acted_by=ctx.user_id)
        try:
            taken_off = reverse_refund(cash.pk, event_id, acted_by=ctx.user_id)
        except CashDoorError as e:
            raise Refused(409, 'refund_not_reversed', f'Nothing was recorded: {e}', cash.pk) from e
        note = (f'Refund of {cents / 100:.2f} settled: the card processor shows it was refunded.{shown} '
                f'{taken_off:.2f} was taken off its documents.')
    else:
        cash.status = 'partially-refunded' if _refunds(cash) else 'complete'
        cash.metadata = {k: v for k, v in cash.metadata.items() if k != 'refund_asked'}
        cash.save(update_fields=['status', 'metadata', 'version', 'dt_modified'])
        note = (f'Refund of {cents / 100:.2f} settled: the card processor shows it was not refunded.{shown} '
                f'Nothing changed, and it may be refunded again.')
    cash.refresh_from_db()
    cash.add_audit_entry('refund_settled', {'amount_cents': cents, 'outcome': said, 'reference': reference,
                                            'by': ctx.user_id})
    cash.save(update_fields=['metadata', 'version', 'dt_modified'])
    logger.info('Cash %s: %s By %s.', cash.pk, note, ctx.user_id)
    return {'id': cash.pk, 'status': cash.status, 'message': note, 'process_note': note}


# ── receive: the gateway's webhook ────────────────────────────────────

def receive(ctx) -> Dict[str, Any]:
    """The one command the public actor reaches (plan §11.7d). The event must carry the provider's signature, made
    with the signing key on the Connection; with no signing key there, every event is refused. Even then the body is
    not trusted: the event is confirmed by asking the provider (Spreedly's show_transaction) before anything is
    looked up or recorded, so an unconfirmed token learns nothing."""
    from apps.transactions.services.cash.spreedly_gateway import SigningKeyMissing
    provider = ctx.data.get('_provider') or ''
    if provider not in PROVIDERS:
        raise Refused(400, 'unknown_provider',
                      f'No payment provider {provider!r} is configured here.',
                      {'providers': list(PROVIDERS)})
    body = ctx.data.get('_body') or {}
    event = body.get('transaction') if isinstance(body, dict) else None
    token = event.get('token') if isinstance(event, dict) else None
    if not token or not isinstance(token, str):
        raise Refused(400, 'no_transaction_token', 'The event names no transaction.')
    try:
        gateway = _gateway()
        signed = gateway.is_signed(event)
    except (CannotCharge, SigningKeyMissing) as e:       # the provider will retry
        logger.error('A payment webhook was refused and nothing was recorded: %s. Enter the signing secret of the '
                     'Spreedly environment as the Signing key, with Workflow > Keys on the Spreedly Connection.', e)
        raise Refused(503, 'webhook_not_set_up', 'This WebClerk cannot check payment events yet.') from e
    if not signed:
        logger.warning('A payment webhook was refused: its signature is not the one the signing key on the Spreedly '
                       'Connection makes.')
        raise Refused(403, 'webhook_signature', 'The event does not carry a signature this WebClerk accepts.')
    try:
        verified = gateway.show_transaction(token).get('transaction', {})
    except Exception as e:  # noqa: BLE001 — the provider will retry; nothing was recorded
        raise Refused(502, 'verification_failed', 'Could not confirm the event.') from e

    from apps.transactions.models import Cash
    cash_id = Cash.objects.filter(gateway_transaction_id=token).values_list('pk', flat=True).first()
    order_ref = str(verified.get('order_id') or '')
    if cash_id is None and order_ref.startswith('wc3-') and order_ref[4:].isdigit():
        cash_id = Cash.objects.filter(pk=int(order_ref[4:]), gateway_transaction_id='') \
            .values_list('pk', flat=True).first()     # a charge whose answer never came
    if cash_id is None:
        return {'status': 'ok'}
    state = verified.get('state', '')
    verified = {**verified, 'token': token}
    if state == 'succeeded':
        record_outcome(cash_id, state='succeeded', txn=verified)
    elif state in ('failed', 'gateway_processing_failed'):
        record_outcome(cash_id, state=state, txn=verified)
    return {'status': 'ok'}


def register() -> None:
    from apps.core.services import access
    from apps.core.services.verbs import PARTY_POSTS, register_command
    register_command('cash', 'pay', pay, says=('is_cash_price', 'message'),
                     shows={'surcharge': 'amount', 'charged': 'amount'}, posts=PARTY_POSTS)
    register_command('cash', 'refund', refund, says=('message',), shows={'refund_cents': 'amount'},
                     posts=(*PARTY_POSTS, 'invoice', 'invoice_line'))
    register_command('cash', 'settle_refund', settle_refund, roles=access.ACCOUNTING_ROLES, says=('message',),
                     posts=(*PARTY_POSTS, 'invoice', 'invoice_line', 'receipt', 'gl_journal', 'alice_observation', 'purchase'))
    register_command('cash', 'receive', receive, needs_record=False, public=True, says=('status',),
                     posts=(*PARTY_POSTS, 'invoice', 'invoice_line'))
