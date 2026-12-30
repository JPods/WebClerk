"""The cash commands — pay, refund, receive (Bill, 2026-09-24; plan §11.6, §13).

    POST /wcapi/cash/                        {purpose: "connection-payservice", invoice_id, method, …}
                                             — everything but the money, for its id
    POST /wcapi/cash/<id>/charge_preview/    what a pay with this card would charge; writes nothing
    POST /wcapi/cash/<id>/pay/               charge it: {payment_method_token, charged: the total shown}
    POST /wcapi/cash/<id>/refund_preview/    what is left to refund, and the parts of {amount_cents?}; writes nothing
    POST /wcapi/cash/<id>/refund/            refund it: {amount_cents?}; a part of a payment that carried a surcharge
                                             also says {money_cents, surcharge_cents}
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
  came is found by its order reference, ``wc3-<cash id>``. The webhook is off as shipped
  (receive, Q792): such a Cash then stays at processing, and says so in its comments.
- **Refund** calls the gateway after the commit, and then records in one commit what it refunded —
  from then the money is spent (it never becomes available again) — reverses applications
  through the cash door for whatever of it was applied, newest first (Bill: a refund
  reverses), and where the Cash is posted posts the refund's journal entry (Q814,
  accounts/services/refund_entry). A process that stops before that commit leaves none of them,
  and the Cash at refund-unknown until a person settles it. A reversal that is refused is finished
  by the next refund; an entry that is refused is said on the Cash, and by check_balances.
"""
from __future__ import annotations

import logging
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, Optional

from django.core.exceptions import ValidationError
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


NO_KEYS = ("Card payments are not set up: the payment gateway's keys must be entered, with Workflow, Keys on its "
           'Connection. Nothing was sent to the gateway.')
NONE_IN_USE = ('Card payments are not set up: no Spreedly Connection is in use. Enter its keys with Workflow, Keys '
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


def _takes_events() -> bool:
    from apps.transactions.services.cash import spreedly_gateway as sg
    try:
        return sg.takes_events()
    except sg.NotSetUp as e:
        logger.error('Card payments are off: %s', e)
        raise CannotCharge(why_not(e)) from e


def _seen(event_id: Optional[str]) -> bool:
    from apps.core.models.pending import Pending
    return bool(event_id) and Pending.objects.filter(
        changes__gateway_event_id=event_id).exists()


# ── pay ───────────────────────────────────────────────────────────────

def _card_token(ctx) -> str:
    token = ctx.data.get('payment_method_token')
    if token in (None, ''):
        raise Refused(400, 'payment_method_token_required',
                      'A card payment needs the payment_method_token from the card form.')
    if not isinstance(token, str) or not token.strip():
        raise Refused(400, 'payment_method_token_invalid',
                      'payment_method_token is the text the card form gives back for the card: send that text as it is, '
                      'not a number, a list or an object. Enter the card again to get a new one. Nothing was charged.')
    return token


def _refuse_another_currency(invoice, gateway) -> None:
    """A card is charged in the currency set on the payment Connection, and only for a document in that currency
    (Bill, 2026-12-28, Q791). A document that names none is in the company's base currency. WebClerk holds every
    amount in the base currency, so a Connection in another one has no figure here to charge: refused too."""
    from apps.accounts.services.exchange_rates import NoRate, base_currency
    charged_in = (gateway.currency or '').strip().upper()
    if not charged_in:
        raise Refused(409, 'currency_not_set',
                      'The payment Connection names no currency to charge in. Enter it (config.currency, such as USD) '
                      'on the Spreedly Connection. Nothing was charged.')
    try:
        base = base_currency()
    except NoRate as e:
        raise Refused(409, 'currency_not_set', f'{e} Enter it, then take the payment. Nothing was charged.') from e
    held = invoice.finance if isinstance(invoice.finance, dict) else {}
    document = str(held.get('exchange_currency') or base).strip().upper()
    if document != charged_in:
        raise Refused(409, 'currency_differs',
                      f'Invoice {invoice.ida or invoice.pk} is in {document} and cards are charged in {charged_in}, the '
                      f'currency of the payment Connection. Take this payment another way, or in {document} through a '
                      f'Connection set to it. Nothing was charged.', {'document': document, 'connection': charged_in})
    if base != charged_in:
        raise Refused(409, 'currency_differs',
                      f'Cards are charged in {charged_in} and WebClerk keeps the amounts of invoice '
                      f'{invoice.ida or invoice.pk} in {base}: the figure to charge would be the wrong one. Take this '
                      f'payment another way. Nothing was charged.', {'document': base, 'connection': charged_in})


#: What the processor calls a card a surcharge may be added to. A charge card is paid off, not drawn from an account.
SURCHARGED_CARDS = ('credit', 'charge card')


def card_type(gateway, token: str) -> str:
    """'credit', 'debit', … as the processor says it of this payment method before it is charged, or 'unknown'.

    Spreedly gives it as bin_metadata.card_type on the payment method, to an organization with its Advanced Vault,
    and null where it does not know (https://developer.spreedly.com/docs/bin-metadata). It is shown and used for this
    charge, and kept nowhere (the token rule, spreedly_gateway). No answer is 'unknown', which carries no surcharge."""
    from apps.transactions.services.cash.spreedly_gateway import GatewayUnanswered, SpreedlyError
    try:
        method = gateway.get_payment_method(token).get('payment_method') or {}
    except (SpreedlyError, GatewayUnanswered) as e:
        logger.warning('The processor did not say what type of card this is, so it carries no surcharge: %s', e)
        return 'unknown'
    said = str((method.get('bin_metadata') or {}).get('card_type') or '').strip().lower()
    if not said:
        logger.warning('The processor names no card type (bin_metadata) for this card, so it carries no surcharge. '
                       'Spreedly gives it to an organization with its Advanced Vault.')
    return said or 'unknown'


#: The status of a Cash whose charge the processor gave no clear answer to: it holds no money until a person says.
CHARGE_UNKNOWN = 'charge-unknown'
#: A charge that was asked for and whose outcome is not recorded. 'processing' is also what a crash leaves.
CHARGE_OUT = ('processing', CHARGE_UNKNOWN)


def uncharged_coaching(cash) -> str:
    """Why a card payment that holds no money yet is not journalized, and what to do about it."""
    if cash.status in CHARGE_OUT:
        return (f'The card charge has no answer yet, so there is no money to post. Settle it first: look up order '
                f'wc3-{cash.pk} with the card processor and record what it shows with Workflow, Settle charge, then '
                f'journalize.')
    return ('The card has not been charged, so there is no money to post. Finish the card payment, then journalize; or '
            'delete this cash record if no payment is coming.')


def _refuse_a_second_charge(cash, invoice) -> None:
    """No card payment of an invoice while another one's outcome is not recorded, from any Cash: the card may have been
    charged already (audit M3; Bill's ruling for refunds, Q789, applied to charges). pay holds the invoice's row."""
    out = type(cash).objects.filter(invoice_id=invoice.pk, purpose=PAYSERVICE, status__in=CHARGE_OUT) \
        .exclude(pk=cash.pk).order_by('pk').first()
    if out is None:
        return
    amount = _d(_held(out).get('charge') or out.amount)
    raise Refused(409, 'charge_unsettled',
                  f'A card payment of {amount:.2f} on invoice {invoice.ida or invoice.pk} was already sent and its outcome '
                  f'is not known: the card may have been charged. Nothing was charged now. Another card payment is taken '
                  f'when accounting or an admin has looked it up with the card processor and recorded what it shows '
                  f'(cash {out.pk}, Workflow, Settle charge).', {'id': out.pk, 'status': out.status})


def _charge_for(ctx) -> Dict[str, Any]:
    """What this Cash would charge, to which invoice, and the surcharge in it: the one computation, for the preview the
    payer sees and for the pay (Bill, 2026-12-28, Q793). It refuses what a pay refuses and writes nothing. The card's
    type is asked before the invoice is locked, and only when the company surcharges cards."""
    from apps.transactions.models import Invoice
    from apps.transactions.services.pricing.dual_pricing import compute_cash_amount, get_dual_pricing_config
    cash, token = ctx.obj, _card_token(ctx)
    if ctx.data.get('method') not in (None, '', 'card'):
        raise Refused(400, 'pay_method_is_card',
                      'A payment through the card form is a card payment: the pay sets the method itself. Send it '
                      'without a method; a check, cash or a transfer is recorded with Enter Cash. Nothing was charged.',
                      {'method': 'card'})
    if cash.purpose != PAYSERVICE or cash.status not in (None, '', 'new', 'pending') or cash.gateway_transaction_id:
        raise Refused(409, 'cash_not_payservice',
                      f'Cash {cash.pk} is already {cash.status or cash.purpose}; a new payment '
                      f'starts with a new naked Cash (POST /wcapi/cash/ '
                      f'{{"purpose": "{PAYSERVICE}"}}).',
                      {'id': cash.pk, 'status': cash.status, 'purpose': cash.purpose})
    # The naked Cash is filled at its pay, under its lock: what it pays comes with the pay (Bill 09-26).
    invoice_id = ctx.data.get('invoice_id') or cash.invoice_id
    if not invoice_id:
        raise Refused(400, 'invoice_required',
                      f'Say which invoice this pays: {{"invoice_id": n, "amount": x, '
                      f'"payment_method_token": "…"}}.')
    if ctx.actor.is_guarded:
        # The naked save named no invoice, so its write-scope check could not see one: the
        # person must be able to see the invoice they pay (a rep, another rep's customer).
        from apps.core.services.record_serialize import visible_queryset
        if not visible_queryset('invoice', actor=ctx.actor)[1].filter(pk=invoice_id).exists():
            raise Refused(404, 'not_found', f'Invoice {invoice_id} not found', {'invoice_id': invoice_id})
    amount = _d(ctx.data.get('amount')).quantize(Decimal('0.01'))
    if amount <= 0:
        raise Refused(400, 'amount_required', 'A payment needs an amount above zero.')

    def read(rows):
        found = rows.filter(pk=invoice_id).first()
        if found is None:
            raise Refused(404, 'not_found', f'Invoice {invoice_id} not found', {'invoice_id': invoice_id})
        balance = _d((found.totals or {}).get('balance'))
        if amount > balance:
            raise Refused(400, 'amount_exceeds_balance',
                          f'Invoice {found.pk} has {balance} to pay; {amount} was asked. Nothing '
                          f'was charged.', {'balance': float(balance), 'amount': float(amount)})
        _refuse_a_second_charge(cash, found)
        return found

    read(Invoice.objects)                # what would be refused is refused before the gateway is asked anything
    try:
        gateway = _gateway()             # before anything is marked processing
    except CannotCharge as e:
        raise Refused(503, 'card_payments_unavailable', str(e))
    pricing_rule = get_dual_pricing_config()
    kind = card_type(gateway, token) if pricing_rule.get('enabled') else ''
    invoice = read(Invoice.objects.select_for_update())
    _refuse_another_currency(invoice, gateway)

    # A card surcharge (dual pricing) is the same share of this payment as of the whole
    # invoice; the invoice is paid the amount, the surcharge is the fee.
    pricing = compute_cash_amount(invoice.totals or {}, 'card')
    fee = Decimal('0')
    if kind in SURCHARGED_CARDS:
        surcharge = _d(pricing['surcharge'])
        cash_total = _d(pricing['amount']) - surcharge
        if surcharge > 0 and cash_total > 0:
            fee = (surcharge * amount / cash_total).quantize(Decimal('0.01'))
    return {'token': token, 'invoice': invoice, 'amount': amount, 'fee': fee, 'charge': amount + fee,
            'rate': pricing['card_rate'], 'is_cash_price': fee == 0, 'card_type': kind,
            'disclosure': str(pricing_rule.get('disclosure_text') or '').replace(
                '{rate}', f"{float(pricing['card_rate']):.1f}") if fee else ''}


def charge_preview(ctx) -> Dict[str, Any]:
    """What a pay with this card would charge, before it is charged: the amount, the surcharge and the total. Writes
    nothing (Bill, 2026-12-28, Q793)."""
    due = _charge_for(ctx)
    return {'amount': float(due['amount']), 'surcharge': float(due['fee']), 'charged': float(due['charge']),
            'card_type': due['card_type'], 'disclosure': due['disclosure']}


def _refuse_an_unseen_surcharge(ctx, due) -> None:
    """The pay sends the total the payer saw. With a surcharge it must be there, and it must be this charge's."""
    seen = ctx.data.get('charged')
    if seen in (None, ''):
        if not due['fee']:
            return
        said = 'the payer has not been shown it'
    else:
        try:
            if Decimal(str(seen)) == due['charge']:
                return
        except ArithmeticError:
            pass
        said = f'the payer was shown {seen}'
    raise Refused(409, 'surcharge_not_shown',
                  f"This card would be charged {due['charge']:.2f} ({due['amount']:.2f} and a surcharge of "
                  f"{due['fee']:.2f}), and {said}. Show it (POST /wcapi/cash/{ctx.obj.pk}/charge_preview/), then pay "
                  f"with that total as \"charged\". Nothing was charged.",
                  {'surcharge': float(due['fee']), 'charged': float(due['charge'])})


def pay(ctx) -> Dict[str, Any]:
    cash, due = ctx.obj, _charge_for(ctx)
    _refuse_an_unseen_surcharge(ctx, due)
    token, invoice, amount, fee, charge = (due[k] for k in ('token', 'invoice', 'amount', 'fee', 'charge'))
    cash.invoice_id = invoice.pk
    cash.customer_id = cash.customer_id or invoice.customer_id
    cash.method = 'card'        # the server's word, whatever the Cash was saved with: the surcharge follows it (Q771)

    meta = cash.metadata if isinstance(cash.metadata, dict) else {}
    if fee > 0:
        meta.setdefault('processing_fees', []).append({
            'type': 'dual-pricing-surcharge', 'rate': due['rate'],
            'amount': float(fee), 'base_total': float(amount)})
    # The payment values wait in metadata.payservice until the gateway says yes (Bill,
    # 2026-09-26): a crash or a decline leaves amount/fee empty, so nothing reads as money.
    meta['payservice'] = {'amount': float(amount), 'fee': float(fee), 'charge': float(charge),
                          'requested_at': timezone.now().isoformat(), 'by': ctx.user_id}
    cash.metadata = meta
    cash.type = 'cash-in'       # a card charge is money received
    cash.status = 'processing'
    cash.gateway = 'spreedly'
    cash.contact_id = cash.contact_id or ctx.user_id
    cash.add_audit_entry('pay_requested', {'amount_cents': _cents(charge), 'fee': float(fee),
                                           'by': ctx.user_id})
    cash.save()

    cash_id = cash.pk
    answer = {'id': cash_id, 'status': 'processing', 'amount': float(amount),
              'surcharge': float(fee), 'charged': float(charge),
              'is_cash_price': due['is_cash_price']}

    def charge_it():
        # What the processor said, as the pay's own word: the payer is told why a card was
        # declined though their role does not view the Cash's gateway_response (which does not
        # keep the sentence either).
        answer['message'] = charge_card(cash_id, token)

    transaction.on_commit(charge_it)
    return answer


def charge_card(cash_id: int, token: str) -> str:
    """After the commit: ask the gateway to charge; stamp its answer; then settle. Returns what
    the processor said of the charge, or that its outcome is unknown."""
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
        return _charge_unknown(cash_id, str(e))          # it may have charged
    except Exception as e:  # noqa: BLE001 — a timeout: the charge may have gone through
        return _charge_unknown(cash_id, f'{type(e).__name__}: {e}')

    txn = result.get('transaction', {})
    _stamp(cash_id, txn)
    said = outcome(txn)
    if said == 'unknown':                                # neither done nor declined
        return _charge_unknown(cash_id, f"state {txn.get('state') or 'none'}: {txn.get('message', '')}")
    try:
        record_outcome(cash_id, state=said, txn=txn)
    except Exception as e:  # noqa: BLE001 — stamped; the webhook settles it
        logger.exception('Cash %s: charged, not yet settled', cash_id)
        _note(cash_id, 'settle_failed', {'message': f'{type(e).__name__}: {e}'})
    return str(txn.get('message') or '')[:300]


@transaction.atomic
def _charge_unknown(cash_id: int, why: str) -> str:
    """The processor may or may not have charged the card: the Cash says so in its status and its comments, for the person
    who settles it, and holds no money. Returns what the payer is told."""
    from apps.core.services.comment_stamp import append_comment
    from apps.transactions.models import Cash
    cash = Cash.objects.select_for_update().get(pk=cash_id)
    if cash.status != 'processing':
        return ''                                        # its event settled it meanwhile
    held = _held(cash)
    amount = f"{_d(held.get('charge') or cash.amount):.2f}"
    cash.status = 'charge-unknown'
    cash.add_audit_entry('gateway_unanswered', {'message': why})
    append_comment(cash, 'process',
                   f'The outcome of the card charge of {amount} is unknown: the card processor gave no clear answer, so the '
                   f'card may have been charged. Look up order wc3-{cash.pk} with the processor and record what it shows '
                   f'with Workflow, Settle charge; until then no other card payment of its invoice is taken.',
                   user=held.get('by'), source='cash~pay')
    cash.save(update_fields=['status', 'metadata', 'comments', 'version', 'dt_modified'])
    return (f'The card processor gave no clear answer to this payment of {amount}, so the card may have been charged. '
            f'Do not pay again: we will look it up with the processor, and the invoice will show it.')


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
    from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice, surcharge_in

    cash = Cash.objects.select_for_update().get(pk=cash_id)
    event_id = txn.get('token') or cash.gateway_transaction_id or f'cash-{cash.pk}'
    if cash.status in ('complete', REFUND_UNKNOWN):
        return None                                  # already settled: a retry changes nothing
    if cash.purpose != PAYSERVICE or cash.status not in CHARGE_OUT:
        # Only a pay-service Cash still waiting on its charge has an outcome to record (scrub-gateway G1, G2). A late or replayed
        # event on one that was refunded, or on a Cash that is no card charge at all, would hand it its whole amount again.
        logger.warning('A charge outcome (%s, event %s) was not recorded on cash %s: it is %s at status %s, not a card charge '
                       'waiting for its answer. Nothing was changed.', state, event_id, cash.pk, cash.purpose or 'no purpose',
                       cash.status or 'none')
        return None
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
        cash.add_audit_entry('gateway_failed', {'state': state, 'message': txn.get('message', '')})
        cash.save()
        return 'failed'

    # The held values move into their places now that the gateway has said yes.
    # A card Cash claimed before metadata.payservice existed carries its amount already (Fable:
    # one in flight across the deploy must not settle as 0).
    held = _held(cash) or {'charge': cash.amount, 'fee': cash.fee_amount}
    cash.type = 'cash-in'       # one in flight across a release may have been saved before its type was
    cash.amount = _d(held.get('charge'))
    cash.fee_amount = _d(held.get('fee'))
    cash.purpose = PAYMENT
    cash.status = 'complete'
    cash.dt_processed = timezone.now()
    # The money arrived: nothing could apply while it was processing (holds_money was
    # false), so all of it but the surcharge is available. Left at 0, every card payment read as drift (Fable).
    cash.available = _d(cash.amount) - surcharge_in(cash)
    cash.gateway_response = {'succeeded': True, 'message': txn.get('message', '')}
    cash.add_audit_entry('gateway_completed', {'amount_cents': _cents(cash.amount)})
    cash.save()

    paid = _d(cash.amount) - _d(cash.fee_amount)      # the surcharge is not the invoice's
    applied = min(paid, _still_open(cash.invoice_id)) if cash.invoice_id else paid
    if applied < paid:
        # The charge was made whatever the invoice became since (paid by check meanwhile): the money is recorded, and
        # what the invoice cannot take stays the customer's, on this Cash.
        from apps.core.services.comment_stamp import append_comment
        append_comment(cash, 'process', f'Invoice {cash.invoice_id} had {applied:.2f} open when this card payment of '
                       f'{paid:.2f} was recorded: {paid - applied:.2f} is not applied. Apply it elsewhere or refund it.',
                       source='cash~pay')
        cash.save(update_fields=['comments', 'version', 'dt_modified'])
    if cash.invoice_id and applied > 0:
        apply_cash_to_invoice(cash.pk, cash.invoice_id, applied, reason='card payment',
                              contact_id=cash.contact_id, gateway_event_id=event_id)
    return 'complete'


def _still_open(invoice_id: int) -> Decimal:
    """What an invoice can still take: its total less what is applied and queued (cash_pending._check_application)."""
    from apps.transactions.models import Invoice
    from apps.transactions.services.cash.cash_pending import _committed
    totals = Invoice.objects.filter(pk=invoice_id).values_list('totals', flat=True).first() or {}
    return max(_d(totals.get('total')).quantize(Decimal('0.01')) - _committed(invoice_id=invoice_id), Decimal('0'))


# ── refund ────────────────────────────────────────────────────────────

def _refunds(cash) -> list:
    meta = cash.metadata if isinstance(cash.metadata, dict) else {}
    return list(meta.get('refunds') or [])


def _whole_cents(ctx, name: str) -> Optional[int]:
    """A number of cents the caller sent, or None where nothing was."""
    sent = ctx.data.get(name)
    if sent in (None, ''):
        return None
    try:
        return int(str(sent))
    except ValueError:
        raise Refused(400, 'refund_amount', f'"{name}" is a whole number of cents: 5000 is 50.00. Nothing was refunded.',
                      name) from None


def _refund_cents(ctx) -> int:
    """How much is asked back: what is left of the payment, where no amount is sent."""
    from apps.transactions.services.cash.cash_pending import left_to_refund
    left, asked = sum(left_to_refund(ctx.obj)), _whole_cents(ctx, 'amount_cents')
    cents = left if asked is None else asked
    if cents <= 0 or cents > left:
        raise Refused(400, 'refund_amount',
                      f'Cash {ctx.obj.pk} has {left / 100:.2f} left to refund; {cents / 100:.2f} '
                      f'was asked.', {'left_cents': left, 'asked_cents': cents})
    return cents


def _is_split_chosen(cash, cents: int) -> bool:
    """Whether a refund of ``cents`` leaves a choice: some of the payment stays, and both its parts have money left."""
    from apps.transactions.services.cash.cash_pending import left_to_refund
    left = left_to_refund(cash)
    return cents < sum(left) and min(left) > 0


def _surcharge_chosen(ctx, cents: int) -> int:
    """How much of this refund is surcharge. The person says it, with how much is the customer's money, on a partial
    refund of a payment that carried one (Bill, 2026-12-28, Q819: "requires user input"); otherwise there is one answer."""
    from apps.transactions.services.cash.cash_pending import left_to_refund, split_in_proportion
    cash = ctx.obj
    money, surcharge = _whole_cents(ctx, 'money_cents'), _whole_cents(ctx, 'surcharge_cents')
    (left_money, left_surcharge), shown = left_to_refund(cash), split_in_proportion(cash, cents)
    if money is None and surcharge is None and not _is_split_chosen(cash, cents):
        # All of it, or only one part has money left: that part gives it.
        return shown[1]
    in_proportion = {'money_cents': shown[0], 'surcharge_cents': shown[1],
                     'left_money_cents': left_money, 'left_surcharge_cents': left_surcharge}
    if money is None or surcharge is None:
        raise Refused(400, 'refund_split_required',
                      f'This payment carried a card surcharge. Say how much of the {cents / 100:.2f} is the customer\'s '
                      f'money and how much is surcharge: in proportion it is {shown[0] / 100:.2f} and {shown[1] / 100:.2f} '
                      f'(money_cents and surcharge_cents). Nothing was refunded.', in_proportion)
    if money + surcharge != cents:
        raise Refused(400, 'refund_split',
                      f'{money / 100:.2f} of the customer\'s money and {surcharge / 100:.2f} of surcharge make '
                      f'{(money + surcharge) / 100:.2f}, and the refund is {cents / 100:.2f}. Change one of them so that they '
                      f'add up. Nothing was refunded.', in_proportion)
    for name, part, left in (("the customer's money", money, left_money), ('the surcharge', surcharge, left_surcharge)):
        if part < 0 or part > left:
            raise Refused(400, 'refund_split',
                          f'{part / 100:.2f} was asked from {name}, which has {left / 100:.2f} left to refund. Enter from 0.00 '
                          f'to {left / 100:.2f} there and the rest in the other. Nothing was refunded.', in_proportion)
    return surcharge


def refund_preview(ctx) -> Dict[str, Any]:
    """What the refund form shows: what is left to refund, and an amount's parts in proportion, for the person to change
    where ``choose`` says there is a choice. Writes nothing (Bill, 2026-12-28, Q819)."""
    from apps.transactions.services.cash.cash_pending import left_to_refund, split_in_proportion
    cents = _refund_cents(ctx)
    money, surcharge = split_in_proportion(ctx.obj, cents)
    return {'left': sum(left_to_refund(ctx.obj)) / 100, 'refund': cents / 100, 'money': money / 100,
            'surcharge': surcharge / 100, 'choose': _is_split_chosen(ctx.obj, cents)}


def _refuse_a_locked_invoice(ctx, refund_of) -> None:
    """A refund opens the invoices it takes money off, so one locked by hand is unlocked first (Bill, 2026-12-28, Q829).
    Asked before the refund is written on the Cash or sent to the gateway: a refused refund moves no money."""
    from apps.transactions.services.cash.unapply_commands import refuse_a_locked_document
    for application, _ in _comes_off(ctx.obj, refund_of)[0]:
        refuse_a_locked_document(ctx, application)


def refund(ctx) -> Dict[str, Any]:
    cash = ctx.obj
    for owed in [r for r in _refunds(cash) if not r.get('reversed')]:
        _refuse_a_locked_invoice(ctx, owed)
        reverse_refund(cash.pk, owed['event_id'], acted_by=ctx.user_id)   # finish what failed
    cash.refresh_from_db()
    asked_before = _refund_asked(cash)
    if asked_before:
        raise Refused(409, 'refund_unsettled',
                      f"A refund of {asked_before['amount_cents'] / 100:.2f} of cash {cash.pk} was asked and its outcome is "
                      f'not known: the money may already have gone back. Look up the charge {cash.gateway_transaction_id} '
                      f'with the card processor, then record what it shows with Workflow, Settle refund (accounting or an '
                      f'admin). Nothing was sent.', {'id': cash.pk, 'status': cash.status})
    from apps.transactions.services import reversal
    if reversal.settled_by_hand(cash):
        # Settled by a person with no token from the processor (settle_charge): WebClerk made no transaction it can
        # name there, and a reference a person typed is never sent as one (Bill, Q866; scrub-gateway S4).
        raise Refused(409, 'charge_settled_by_hand',
                      f'Nothing was sent. The card charge of cash {cash.ida or cash.pk} was settled by hand (Workflow, Settle '
                      f'charge), so WebClerk holds no transaction of its own to refund'
                      f'{f"; the reference recorded for it is {cash.reference_number}" if cash.reference_number else ""}. '
                      f'To send the money back, {reversal.AT_THE_PROCESSOR}.',
                      {'id': cash.pk, 'status': cash.status, 'reference_number': cash.reference_number})
    if cash.status not in ('complete', 'partially-refunded') or not cash.gateway_transaction_id:
        raise Refused(409, 'cash_not_refundable',
                      f'Cash {cash.pk} is {cash.status or "not charged"}; only a completed card '
                      f'payment can be refunded.', {'id': cash.pk, 'status': cash.status})
    cents = _refund_cents(ctx)
    surcharge_cents = _surcharge_chosen(ctx, cents)
    _refuse_a_locked_invoice(ctx, {'amount_cents': cents, 'surcharge_cents': surcharge_cents})

    cash.add_audit_entry('refund_requested', {'amount_cents': cents, 'surcharge_cents': surcharge_cents, 'by': ctx.user_id})
    # Written before the gateway is asked and taken off by its answer, so a second click, a time-out or a
    # crash in between leaves the Cash saying that a refund is out (Bill, 2026-12-28, Q789).
    # Its status says it too, for that is what accounting reads on its list: until there is an answer, it is unknown.
    cash.metadata['refund_asked'] = {'amount_cents': cents, 'surcharge_cents': surcharge_cents, 'by': ctx.user_id,
                                     'dt': timezone.now().isoformat()}
    cash.status = 'refund-unknown'
    cash.save(update_fields=['status', 'metadata', 'version', 'dt_modified'])
    cash_id, user_id = cash.pk, ctx.user_id
    answer = {'id': cash_id, 'refund_cents': cents, 'message': ''}
    transaction.on_commit(lambda: answer.update(message=refund_card(cash_id, cents, user_id)))
    return answer


#: The status of a Cash with a refund that was asked and whose outcome is not recorded, from the asking until the
#: processor or a person says: its money stands as it was.
REFUND_UNKNOWN = 'refund-unknown'


def _refund_asked(cash) -> Optional[Dict[str, Any]]:
    """The refund the gateway was asked for and whose outcome is not recorded, or None."""
    meta = cash.metadata if isinstance(cash.metadata, dict) else {}
    return meta.get('refund_asked') or None


def _no_refund_out(cash) -> None:
    """Nothing was refunded: the Cash is as it was before that refund was asked. The caller saves."""
    cash.metadata = {k: v for k, v in (cash.metadata or {}).items() if k != 'refund_asked'}
    cash.status = 'partially-refunded' if _refunds(cash) else 'complete'


@transaction.atomic
def _refund_failed(cash_id: int, cents: int, message: str) -> None:
    """The gateway said no, or was never asked: nothing was refunded, and another refund may be tried."""
    from apps.transactions.models import Cash
    cash = Cash.objects.select_for_update().get(pk=cash_id)
    _no_refund_out(cash)
    cash.add_audit_entry('refund_failed', {'amount_cents': cents, 'message': message})
    cash.save(update_fields=['status', 'metadata', 'version', 'dt_modified'])


@transaction.atomic
def _refund_unknown(cash_id: int, cents: int, why: str, acted_by: Optional[int]) -> str:
    """The processor may or may not have refunded (L2b-047): the Cash says so where a person reads it,
    its comments, and nothing on it or its documents is changed. Returns the same words."""
    from apps.core.services.comment_stamp import append_comment
    from apps.transactions.models import Cash
    cash = Cash.objects.select_for_update().get(pk=cash_id)
    message = (f'The outcome of the refund of {cents / 100:.2f} is unknown: the card processor gave no clear '
               f'answer, so the money may already have gone back to the customer. Look up the charge '
               f'{cash.gateway_transaction_id} with the processor and record what it shows with Workflow, Settle '
               f'refund; until then no other refund of this Cash is sent. Its money and its invoice were not changed.')
    cash.metadata['refund_asked'] = {**(_refund_asked(cash) or {}), 'answered': True}      # it answered, and not clearly
    cash.add_audit_entry('refund_unknown', {'amount_cents': cents, 'message': why, 'by': acted_by})
    append_comment(cash, 'process', message, user=acted_by, source='cash~refund')
    cash.save(update_fields=['metadata', 'comments', 'version', 'dt_modified'])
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
    logger.info('Cash %s: the card processor refunded %s cents (%s); recording it', cash_id, cents, event_id)
    return _keep_refund(cash_id, cents, event_id, acted_by)


@transaction.atomic
def _keep_refund(cash_id: int, cents: int, event_id: str, acted_by: Optional[int]) -> str:
    """What the gateway refunded, its reversal and its journal entry, in one transaction: a stop part way leaves none of
    them, and the Cash still says a refund is out (refund-unknown), which a person settles. Recorded apart, a refund
    could stand with no entry and nothing said so (review of release/next-20261228, S1). What is refused, and is no
    stop, is kept without that part and said: the money did go back. Returns what the person is told."""
    record_refund(cash_id, cents, event_id=event_id, acted_by=acted_by)
    try:
        reverse_refund(cash_id, event_id, acted_by=acted_by)
    except Exception as e:  # noqa: BLE001 — recorded; the next refund finishes it
        logger.exception('Cash %s: refund %s recorded, not yet reversed', cash_id, event_id)
        _note(cash_id, 'refund_reversal_pending', {'message': f'{type(e).__name__}: {e}'})
    try:
        _post_refund(cash_id, event_id)
    except Exception as e:  # noqa: BLE001 — the money went back whatever the journal says; the person is told
        logger.exception('Cash %s: refund %s recorded, not posted', cash_id, event_id)
        return _refund_not_posted(cash_id, cents, _in_words(e), acted_by)
    return ''


def _in_words(e: Exception) -> str:
    return '; '.join(e.messages) if isinstance(e, ValidationError) else str(e)


@transaction.atomic
def _post_refund(cash_id: int, event_id: str) -> None:
    """The journal entry of a refund just recorded, where its Cash is posted already (Bill, 2026-12-28, Q814: "post
    with the refund"); one not posted yet posts it when it is journalized."""
    from apps.accounts.services.refund_entry import post_refund_entry
    from apps.transactions.models import Cash
    cash = Cash.objects.select_for_update().get(pk=cash_id)
    post_refund_entry(cash, next(r for r in _refunds(cash) if r['event_id'] == event_id))


@transaction.atomic
def _refund_not_posted(cash_id: int, cents: int, why: str, acted_by: Optional[int]) -> str:
    """The refund is made and recorded, and the journal lacks its entry: the Cash says so, and how to post it."""
    from apps.core.services.comment_stamp import append_comment
    from apps.transactions.models import Cash
    cash = Cash.objects.select_for_update().get(pk=cash_id)
    message = (f'The refund of {cents / 100:.2f} was made, and its journal entry was not posted: {why} When that is '
               f'corrected, unjournalize this cash and journalize it again: that posts the refund with it.')
    cash.add_audit_entry('refund_not_posted', {'amount_cents': cents, 'message': why, 'by': acted_by})
    append_comment(cash, 'process', message, user=acted_by, source='cash~refund')
    cash.save(update_fields=['metadata', 'comments', 'version', 'dt_modified'])
    return message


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
                    'surcharge_cents': _refund_asked(cash)['surcharge_cents'],       # as the person who asked chose
                    'dt': timezone.now().isoformat(), 'by': acted_by})
    total = sum(int(r['amount_cents']) for r in refunds)
    cash.metadata = {**(cash.metadata or {}), 'refunds': refunds}
    cash.metadata.pop('refund_asked', None)
    cash.status = 'refunded' if total >= _cents(cash.amount) else 'partially-refunded'
    cash.add_audit_entry('gateway_refund', {'amount_cents': cents})
    cash.save()
    refresh_cash_available(cash)
    return cash.status


def _comes_off(cash, refund_of) -> tuple:
    """([(application, how much of it)], what is on none of them): what a refund takes off the documents of its Cash,
    newest first. Money the Cash still holds unapplied is refunded first; only the rest was on a document. The refund's
    part of the surcharge was on none (cash_pending.refund_parts). ``refund_of``: an entry of metadata.refunds, or one
    not made yet. The reversal does this, and the lock is asked about it before."""
    from apps.transactions.services.cash import cash_door
    from apps.transactions.services.cash.cash_pending import _applied, refund_parts, surcharge_in
    from apps.transactions.services.cash.cash_pending_receipt import _applied as _applied_ap
    before = sum(refund_parts(r)[0] for r in _refunds(cash) if r != refund_of) / Decimal(100)
    unapplied = (_d(cash.signed_amount) - surcharge_in(cash) - _applied(cash_id=cash.pk)
                 + _applied_ap(cash_id=cash.pk) - before)
    left = refund_parts(refund_of)[0] / Decimal(100) - max(unapplied, Decimal('0'))
    takes = []
    for application in reversed(cash_door._applications(cash=cash)):
        if left <= 0:
            break
        live = cash_door.live(application)
        if live > 0:
            takes.append((application, min(live, left)))
            left -= takes[-1][1]
    return takes, left


@transaction.atomic
def reverse_refund(cash_id: int, event_id: str, *, acted_by: Optional[int] = None) -> Decimal:
    """Take a recorded refund off the documents it was applied to (_comes_off). Returns what was reversed."""
    from apps.transactions.models import Cash
    from apps.transactions.services.cash import cash_door
    from apps.transactions.services.cash.cash_pending import refresh_cash_available

    cash = Cash.objects.select_for_update().get(pk=cash_id)
    refunds = _refunds(cash)
    entry = next((r for r in refunds if r.get('event_id') == event_id), None)
    if entry is None or entry.get('reversed'):
        return Decimal('0')
    takes, left = _comes_off(cash, entry)
    reversed_total = Decimal('0')
    for n, (application, take) in enumerate(takes):
        cash_door.reverse_application(application, 'card refund', acted_by=acted_by,
                                      amount=-take, gateway_event_id=f'{event_id}:{n}')
        reversed_total += take
    if left > 0:
        raise cash_door.CashDoorError(
            f'refund {event_id} of cash {cash.pk}: {left} is neither unapplied nor on a '
            f'document — the cash was over-refunded')
    # Each refunded dollar is in one Pending (Bill, Q865): what came off a document is in that application's reversal, above;
    # the rest, money the cash held unapplied and the refund's part of a surcharge, was on no document and is said here.
    on_none = Decimal(int(entry['amount_cents'])) / Decimal(100) - reversed_total
    if on_none > 0:
        cash_door.record_refund(cash, on_none, event_id)

    cash.refresh_from_db()
    refunds = _refunds(cash)
    for r in refunds:
        if r.get('event_id') == event_id:
            r['reversed'] = True
    cash.metadata = {**(cash.metadata or {}), 'refunds': refunds}
    cash.save(update_fields=['metadata', 'version', 'dt_modified'])
    refresh_cash_available(cash)
    return reversed_total


# ── settle_refund, settle_charge: what a person found out ─────────────

#: How long the gateway may still be answering (30 seconds for a void, then 30 for a credit, and to spare).
STILL_ASKING_SECONDS = 180


def _still_asking(since) -> bool:
    return bool(since) and (timezone.now() - datetime.fromisoformat(since)).total_seconds() < STILL_ASKING_SECONDS


def _reference(ctx) -> str:
    """The processor's reference a person typed, checked before any of it is kept: it goes into the audit trail and the
    comments, and a card's number belongs in neither (audit M4, 2026-12-28). What is refused is not repeated."""
    from apps.core.utils.secret_guard import holds_card_number, scan
    reference = str(ctx.data.get('reference') or '').strip()
    if holds_card_number(reference):
        raise Refused(400, 'reference_is_a_card_number',
                      "That looks like a card's number, which WebClerk never keeps. Enter the reference the card "
                      'processor gives the transaction, such as its transaction token. Nothing was recorded.', 'reference')
    if scan(reference):
        raise Refused(400, 'reference_is_a_secret',
                      'That looks like a password or a key, which WebClerk never keeps here. Enter only the reference the '
                      'card processor gives the transaction. Nothing was recorded.', 'reference')
    if len(reference) > 100:
        raise Refused(400, 'reference_too_long',
                      f'The reference is {len(reference)} characters and 100 are kept. Enter only the one the card '
                      f'processor gives the transaction. Nothing was recorded.', 'reference')
    return reference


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
    if not asked.get('answered') and _still_asking(asked['dt']):
        raise Refused(409, 'refund_in_progress',
                      f'The card processor is still being asked for this refund. Look at cash {cash.pk} again in a few '
                      f'minutes, and settle it then if its outcome is still unknown.', cash.pk)
    cents, reference = int(asked['amount_cents']), _reference(ctx)
    if said == 'refunded':
        _refuse_a_locked_invoice(ctx, asked)
    shown = f' Its reference there: {reference}.' if reference else ''
    if said == 'refunded':
        event_id = f"settled-{cash.pk}-{asked['dt']}"
        record_refund(cash.pk, cents, event_id=event_id, acted_by=ctx.user_id)
        try:
            taken_off = reverse_refund(cash.pk, event_id, acted_by=ctx.user_id)
        except CashDoorError as e:
            raise Refused(409, 'refund_not_reversed', f'Nothing was recorded: {e}', cash.pk) from e
        try:
            _post_refund(cash.pk, event_id)
        except (ValueError, ValidationError) as e:
            raise Refused(409, 'refund_not_posted', f'Nothing was recorded, because the journal entry of the refund '
                          f'cannot be posted: {_in_words(e)}', cash.pk) from e
        note = (f'Refund of {cents / 100:.2f} settled: the card processor shows it was refunded.{shown} '
                f'{taken_off:.2f} was taken off its documents.')
    else:
        _no_refund_out(cash)
        cash.save(update_fields=['status', 'metadata', 'version', 'dt_modified'])
        note = (f'Refund of {cents / 100:.2f} settled: the card processor shows it was not refunded.{shown} '
                f'Nothing changed, and it may be refunded again.')
    cash.refresh_from_db()
    cash.add_audit_entry('refund_settled', {'amount_cents': cents, 'outcome': said, 'reference': reference,
                                            'by': ctx.user_id})
    cash.save(update_fields=['metadata', 'version', 'dt_modified'])
    logger.info('Cash %s: %s By %s.', cash.pk, note, ctx.user_id)
    return {'id': cash.pk, 'status': cash.status, 'message': note, 'process_note': note}


def settle_charge(ctx) -> Dict[str, Any]:
    """A person records what the processor shows of a charge whose outcome was unknown (audit M3):
    {"outcome": "charged", "reference": "…"} | {"outcome": "not-charged"}. Charged: the Cash is paid and applied to its
    invoice, as the gateway's own answer would. Not charged: the Cash is failed, and the invoice may be paid by card again."""
    from apps.transactions.models import Cash
    from apps.transactions.services.cash.cash_door import CashDoorError
    cash, said, held = ctx.obj, ctx.data.get('outcome'), _held(ctx.obj)
    if cash.purpose != PAYSERVICE or cash.status not in CHARGE_OUT:
        from apps.transactions.services import ended
        by_hand = (f' Its status {cash.status} was set by hand, and no card was charged through WebClerk for it. To take it '
                   f'back, set its status to void or canceled and save, or delete it; then enter the payment again. '
                   f'{ended.ENTERED_BY_HAND}' if cash.status in CHARGE_OUT and not ended.in_doubt(cash) else '')
        raise Refused(409, 'no_charge_to_settle', f'Cash {cash.ida or cash.pk} has no card charge whose outcome is unknown.{by_hand}', cash.pk)
    if said not in ('charged', 'not-charged'):
        raise Refused(400, 'outcome_required',
                      'Say what the card processor shows for this charge: {"outcome": "charged", "reference": "…"} or '
                      '{"outcome": "not-charged"}.', {'outcomes': ['charged', 'not-charged']})
    if cash.status != CHARGE_UNKNOWN and _still_asking(held.get('requested_at')):
        raise Refused(409, 'charge_in_progress',
                      f'The card processor is still being asked for this charge. Look at cash {cash.pk} again in a few '
                      f'minutes, and settle it then if its outcome is still unknown.', cash.pk)
    reference, amount = _reference(ctx), _d(held.get('charge') or cash.amount)
    shown = f' Its reference there: {reference}.' if reference else ''
    if said == 'charged':
        if not reference:
            raise Refused(400, 'reference_required',
                          "Enter the card processor's reference for the charge (its transaction token): it shows the charge "
                          'was made. Nothing was recorded.', 'reference')
        # The token the processor gave with an unclear answer is the charge's own, and a refund is asked for by it. Where
        # none came, what the person typed is an outside reference: it is kept as the Cash's reference_number and never
        # as the charge's token, so no refund is sent against a transaction this system did not make (Bill, Q866; S4).
        from django.db.models import Q
        from apps.transactions.services import reversal
        token = cash.gateway_transaction_id
        other = Cash.objects.filter(Q(gateway_transaction_id=reference) | (Q(reference_number=reference) & ~Q(gateway__in=('', 'manual')))
                                    ).exclude(pk=cash.pk).values_list('pk', flat=True).first()
        if other:
            raise Refused(409, 'reference_in_use',
                          f'That reference is already the charge of cash {other}. Look the charge up again: order '
                          f'wc3-{cash.pk} at the processor. Nothing was recorded.', {'id': other})
        try:
            record_outcome(cash.pk, state='succeeded', txn={**({'token': token} if token else {}), 'message': 'Settled by a person.'})
        except (ValueError, CashDoorError) as e:
            raise Refused(409, 'charge_not_recorded', f'Nothing was recorded: {e}', cash.pk) from e
        note = f'Card charge of {amount:.2f} settled: the card processor shows it was charged.{shown} It is recorded as paid.'
        if not token:
            Cash.objects.filter(pk=cash.pk).update(reference_number=reference)
            note += (f' The processor gave WebClerk no token for it, so Refund card is not offered: to send this money back, '
                     f'{reversal.AT_THE_PROCESSOR}.')
    else:
        record_outcome(cash.pk, state='not-charged', txn={'message': 'The card processor shows it was not charged.'})
        note = (f'Card charge of {amount:.2f} settled: the card processor shows it was not charged.{shown} The invoice may '
                f'be paid by card again, with a new payment.')
    cash.refresh_from_db()
    cash.add_audit_entry('charge_settled', {'amount_cents': _cents(amount), 'outcome': said, 'reference': reference,
                                            'by': ctx.user_id})
    cash.save(update_fields=['metadata', 'version', 'dt_modified'])
    logger.info('Cash %s: %s By %s.', cash.pk, note, ctx.user_id)
    return {'id': cash.pk, 'status': cash.status, 'message': note, 'process_note': note}


# ── receive: the gateway's webhook ────────────────────────────────────

def receive(ctx) -> Dict[str, Any]:
    """The one command the public actor reaches (plan §11.7d). It is off in this release and refuses every event,
    before reading its body or opening a key, unless config.webhook_on on the Connection in use is true (Bill, 2026-12-28, Q792: "off
    and say so. Turning it on is a support issue"). When it is on: the event must carry the provider's signature, made
    with the signing key on the Connection; with no signing key there, every event is refused. Even then the body is
    not trusted: the event is confirmed by asking the provider (Spreedly's show_transaction) before anything is
    looked up or recorded, so an unconfirmed token learns nothing."""
    from apps.transactions.services.cash.spreedly_gateway import SigningKeyMissing
    provider = ctx.data.get('_provider') or ''
    if provider not in PROVIDERS:
        raise Refused(400, 'unknown_provider',
                      f'No payment provider {provider!r} is configured here.',
                      {'providers': list(PROVIDERS)})
    try:
        gateway = _gateway() if _takes_events() else None
    except CannotCharge as e:                            # logged there; the provider will retry
        raise Refused(503, 'webhook_not_set_up', 'This WebClerk cannot check payment events yet.') from e
    if gateway is None:
        logger.warning('A payment event was refused: the webhook is off (config.webhook_on on the Spreedly '
                       'Connection). Turning it on is done with WebClerk support.')
        raise Refused(503, 'webhook_off', 'This WebClerk does not take payment events: its webhook is switched off. '
                      'Nothing was read or recorded.')
    body = ctx.data['_read_event']()                     # parsed here, and not before the switch is asked
    event = body.get('transaction') if isinstance(body, dict) else None
    token = event.get('token') if isinstance(event, dict) else None
    if not token or not isinstance(token, str):
        raise Refused(400, 'no_transaction_token', 'The event names no transaction.')
    try:
        signed = gateway.is_signed(event)
    except SigningKeyMissing as e:       # the provider will retry
        logger.error('A payment webhook was refused and nothing was recorded: %s. Enter the signing secret of the '
                     'Spreedly environment as the Signing key, with Workflow, Keys on the Spreedly Connection.', e)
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
        cash_id = Cash.objects.filter(pk=int(order_ref[4:]), gateway_transaction_id='', purpose=PAYSERVICE,
                                      status__in=CHARGE_OUT).values_list('pk', flat=True).first()     # a charge whose answer never came
    state = verified.get('state', '')
    if cash_id is None:
        if state == 'succeeded':        # money at the processor and no record of it here: a fault somebody must see
            logger.error('A confirmed card charge has no cash record here: transaction %s, order reference %s. Nothing was '
                         'recorded. Find the charge at the card processor and record or refund it.', token, order_ref or 'none')
        return {'status': 'ok'}
    verified = {**verified, 'token': token}
    if state == 'succeeded':
        record_outcome(cash_id, state='succeeded', txn=verified)
    elif state in ('failed', 'gateway_processing_failed'):
        record_outcome(cash_id, state=state, txn=verified)
    return {'status': 'ok'}


def register() -> None:
    from apps.core.services import access
    from apps.core.services.verbs import PARTY_POSTS, register_command
    # Bill, 2026-12-28, Q813. A customer pays their own invoice on the portal, as before.
    charge_roles = (*access.CARD_CHARGE_ROLES, *access.PORTAL_ORDER_ROLES)
    register_command('cash', 'charge_preview', charge_preview, roles=charge_roles, says=('card_type', 'disclosure'),
                     shows={'surcharge': 'amount', 'charged': 'amount'})
    register_command('cash', 'pay', pay, roles=charge_roles, says=('is_cash_price', 'message'),
                     shows={'surcharge': 'amount', 'charged': 'amount'}, posts=PARTY_POSTS)
    register_command('cash', 'refund_preview', refund_preview, roles=access.ACCOUNTING_ROLES, says=('choose',),
                     shows={'left': 'amount', 'refund': 'amount', 'money': 'amount', 'surcharge': 'amount'})
    register_command('cash', 'refund', refund, roles=access.ACCOUNTING_ROLES, says=('message',), shows={'refund_cents': 'amount'},
                     posts=(*PARTY_POSTS, 'invoice', 'invoice_line', 'gl_journal'))
    register_command('cash', 'settle_refund', settle_refund, roles=access.ACCOUNTING_ROLES, says=('message',),
                     posts=(*PARTY_POSTS, 'invoice', 'invoice_line', 'receipt', 'gl_journal', 'alice_observation', 'purchase'))
    register_command('cash', 'settle_charge', settle_charge, roles=access.ACCOUNTING_ROLES, says=('message',),
                     posts=(*PARTY_POSTS, 'invoice', 'invoice_line'))
    register_command('cash', 'receive', receive, needs_record=False, public=True, says=('status',),
                     posts=(*PARTY_POSTS, 'invoice', 'invoice_line'))
