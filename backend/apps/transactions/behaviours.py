"""The documents' code hooks — what a quote, order, invoice, purchase or workorder does on
a save that other records do not.

Until 2026-09-24 this work lived in ``save_transaction_with_lines`` behind its own route,
``/wcapi/transaction/save/``. Bill ruled one door per verb: the route is deleted and its
work moves here (plan: Allie ``readmes/assessments/2026-09-24-one-route-per-verb.md`` §4).
What moved, and where:

- transfer-quantity and stock checks → ``before_save`` (ported, not dropped);
- the lines themselves → the door's line engine (``save_line_processing``);
- totals and the invoice's ledger → the door's flush — the base owns money (§5), so no
  hook posts a ledger;
- erosion detection → ``after_save``: it reads the totals the flush wrote.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List

from apps.core.services.behaviours import HookContext, ModelBehaviour, register
from apps.core.services.door import Refused
from apps.transactions.services import ended, reversal
from apps.transactions.services.party_fill import take_company_blocks, take_party, take_party_from, take_exchange_rate
from apps.transactions.services.reprice import reprice_lines
from apps.transactions.services.browser_totals import check_preview
from apps.transactions.services.journal_blocks import NO_JOURNAL, PLANNED, SIGNOFF_REQUEST

logger = logging.getLogger(__name__)

DOCUMENT_MODELS = ('quote', 'order', 'invoice', 'purchase', 'workorder')


def _line_qty(line_data: Dict[str, Any]) -> float:
    """The line quantity a check reads: quantity.active. No fallbacks — staged is a
    creation snapshot, placed/actioned are retired."""
    qty = line_data.get('quantity') or {}
    if not isinstance(qty, dict):
        return 0.0
    return float(qty.get('active', 0) or 0)


def stock_available(item) -> float:
    """What an item has for an invoice: its available stock (on hand less allocated), or its
    on hand where nothing is allocated. The one figure the stock warning reads and a
    conversion fills from."""
    qty = dict((item.quantity if item else None) or {})
    return float(qty.get('available', qty.get('on_hand', 0)) or 0)


def check_transfer(model_key: str, parent_model: str, lines: List[Dict[str, Any]]) -> None:
    """Refuse new lines that take more than their source has left.

    Parent-child pairs only (quote→order, quote→invoice, order→invoice, purchase→receipt;
    ``line_parent.PARENT_OF``): the quantity asked of each source line, summed, may not exceed
    its remaining in the same direction. A transfer the other way (a return, a credit) adds
    backlog — the user is in control of that (Bill, 2026-09-17). Every other conversion is
    history and consumes nothing. Stock never refuses: see ``stock_warnings``.
    """
    from apps.core.utils import registry
    from apps.transactions.services.line_parent import PARENT_OF

    check_remaining = any(parent.lower() == f'{parent_model}line'
                          for parent, _key in PARENT_OF.get(f'{model_key}line', ()))
    if not check_remaining:
        return

    SourceLine = registry.resolve(f'{parent_model}line')
    if SourceLine is None:
        raise Refused(400, 'unknown_parent_model',
                      f'This {model_key} names parent {parent_model!r}, which has no lines.',
                      {'parent_model': parent_model})

    by_source: Dict[int, float] = {}
    for line in lines:
        if not isinstance(line, dict) or line.get('id') is not None:
            continue
        qty = _line_qty(line)
        if qty <= 0:
            continue
        source = ((line.get('refs') or {}).get('source') or {}).get(f'{parent_model}_line_id')
        if source:
            by_source[int(source)] = by_source.get(int(source), 0.0) + qty

    if by_source:
        held = {s.pk: s for s in
                SourceLine.objects.select_for_update().filter(pk__in=list(by_source))}
        for source_id, requested in by_source.items():
            src = held.get(source_id)
            remaining = float(((src.quantity if src else None) or {}).get('remaining', 0) or 0)
            same_direction = (requested >= 0) == (remaining >= 0)
            if src is None or (same_direction and abs(requested) > abs(remaining) + 1e-9):
                raise Refused(
                    400, 'transfer_exceeds_remaining',
                    f'{parent_model} line {source_id} has {remaining:g} left; this '
                    f'{model_key} asks for {requested:g}.',
                    {'source_model': parent_model, 'source_line_id': source_id,
                     'requested': requested, 'remaining': remaining})


def stock_warnings(lines: List[Dict[str, Any]]) -> List[str]:
    """What an invoice's lines take below zero stock, in words, before they are saved: new lines
    and quantities raised alike. It warns and never refuses (Bill, 2026-12-17: "even stocking
    items can be invoiced to drive inventories negative. We warn, not police"). The missing
    layers are a deficit the next receipt settles."""
    from apps.products.models import Item
    from apps.transactions.models import InvoiceLine

    sent = [l for l in lines if isinstance(l, dict)]
    ids = [int(l['id']) for l in sent if str(l.get('id') or '').isdigit()]
    held = {l.pk: l for l in InvoiceLine.objects.filter(pk__in=ids)}
    more: Dict[int, float] = {}
    for line in sent:
        was = held.get(int(line['id'])) if str(line.get('id') or '').isdigit() else None
        if 'active' not in (line.get('quantity') or {}):
            continue
        item = line.get('item') or {}
        item_id = (item.get('id') or item.get('item_id') or line.get('item_fk_id')
                   or (was.item_fk_id if was else None))
        if item_id:
            before = float((was.quantity or {}).get('active') or 0) if was else 0.0
            more[int(item_id)] = more.get(int(item_id), 0.0) + _line_qty(line) - before
    said = []
    for item in Item.objects.filter(pk__in=[pk for pk, qty in more.items() if qty > 0]):
        available, takes = stock_available(item), more[item.pk]
        if item.is_not_tracked or takes <= available + 1e-9:      # labor, freight: no stock to run out of
            continue
        said.append(f'{item.sku or item.ida} had {available:g} available and this invoice takes {takes:g}: '
                    f'its stock is now {available - takes:g}. Look for a receipt not entered or a count to correct.')
    return said


class LockableBehaviour(ModelBehaviour):
    """A document a person can lock by hand: every verb on it asks the lock first
    (services/document_lock.py). The one place the door asks, for a document and a receipt alike."""

    def hook(self, moment: str, ctx: HookContext) -> None:
        from apps.transactions.services.document_lock import LOCKABLE_MODELS, refuse_if_locked
        if moment == 'before' and ctx.model_key in LOCKABLE_MODELS:
            refuse_if_locked(ctx)
        super().hook(moment, ctx)


class DocumentBehaviour(LockableBehaviour):
    """Every document: takes its party's values when its customer or vendor is set
    (services/party_fill.py; its company defaults are the save door's, core/services/defaults.py),
    reprices its lines when its party or price level changed (services/reprice.py), a transfer
    takes no more than its source has left, and a locked one refuses what its lock stops
    (services/document_lock.py)."""
    MADE_IN_NEEDS = ('customer', 'vendor')

    def before_save(self, ctx: HookContext) -> None:
        take_party(ctx)
        take_party_from(ctx)
        take_exchange_rate(ctx)
        take_company_blocks(ctx)          # the blocks the party table gives to the company
        lines = ctx.data.get('lines')
        parent_model = getattr(ctx.obj, 'parent_model', None)
        if lines and parent_model and getattr(ctx.obj, 'parent_id', None):
            check_transfer(ctx.model_key, str(parent_model), lines)
        # Release is a money step: an incomplete document is refused with coaching; the same
        # document saves as it is (validate_status.REQUIRES; the team, 2026-11-06).
        if 'status' in ctx.changed and ctx.obj.status == 'released':
            from apps.transactions.services import validate_status
            missing = validate_status.incomplete(ctx.obj, ctx.model_key, lines)
            if missing:
                raise Refused(409, 'incomplete_document',
                              validate_status.incomplete_coaching(ctx.model_key, 'release', missing),
                              {'missing': missing})

    #: The figures the browser showed while editing (readme 107); compared after the save.
    #: Who a party block is taken from: the ship-to search and the contacts button (party_fill.take_party_from).
    SIGNALS = {'_totals_preview': dict, '_party_from': dict}

    def after_save(self, ctx: HookContext) -> None:
        """A sell document whose party or price level changed reprices its lines (106 rule 5);
        the browser's preview, if sent, is checked against what was saved."""
        reprice_lines(ctx)
        check_preview(ctx)


class OrderBehaviour(DocumentBehaviour):
    """An order records the discount it gave away."""

    def after_save(self, ctx: HookContext) -> None:
        super().after_save(ctx)
        from apps.accounts.services.value_erosion import detect_discount_erosion
        detect_discount_erosion(ctx.obj)


class InvoiceBehaviour(DocumentBehaviour):
    """An invoice records the margin it lost against its order and quote, and the
    discount it gave away. Both replace their earlier record, so a re-save is safe. It says
    which items its lines take below zero stock. A journalized one is reversed and not ended (Q849)."""

    def before_save(self, ctx: HookContext) -> None:
        reversal.before(ctx)
        super().before_save(ctx)
        ctx.messages.extend(stock_warnings(ctx.data.get('lines') or []))

    def after_save(self, ctx: HookContext) -> None:
        super().after_save(ctx)
        from apps.accounts.services.value_erosion import (detect_discount_erosion,
                                                          detect_margin_erosion)
        detect_margin_erosion(ctx.obj)
        detect_discount_erosion(ctx.obj)
        from apps.transactions.services.pricing.commission_compute import fill_credit_memo
        ctx.messages.extend(fill_credit_memo(ctx))
        if ctx.is_update and ctx.data.get('lines'):
            from apps.transactions.services.fulfillment.packages import follow_invoice
            ctx.messages.extend(follow_invoice(ctx.obj))

    def judge_stored(self, ctx: HookContext) -> None:
        reversal.refuse_moved(ctx)
        reversal.refuse_hidden(ctx)
        reversal.refuse_ended(ctx)


class PurchaseBehaviour(DocumentBehaviour):
    """A purchase whose goods came in keeps its parent, and its receipts end before it does (Q834)."""

    def judge_stored(self, ctx: HookContext) -> None:
        reversal.refuse_moved(ctx)
        reversal.refuse_hidden(ctx)


class WorkOrderBehaviour(DocumentBehaviour):
    """A workorder whose work was done is not hidden, and one that is journalized is not ended (Q834)."""

    def judge_stored(self, ctx: HookContext) -> None:
        reversal.refuse_hidden(ctx)


class CashBehaviour(ModelBehaviour):
    """A Cash names only a document its writer can see — the old cash/process/ loaded any
    invoice by id, so anyone signed in could charge anyone's. A connection-payservice Cash is
    saved fully populated except its money (plan §13a; Bill, 2026-09-26): pay holds the payment
    values in metadata.payservice, and they move into amount/fee only when the gateway says yes."""
    MADE_IN_NEEDS = ('customer', 'vendor')

    DOCUMENTS = (('invoice_id', 'invoice'), ('receipt_id', 'receipt'), ('purchase_id', 'purchase'))
    #: What a save may not change once money has moved on this Cash (Fable review): a
    #: charged Cash reset to empty could be charged again; a re-pointed one names one
    #: document while its money sits on another.
    SETTLED_FIELDS = frozenset({'purpose', 'status', 'type', 'gateway_transaction_id',
                                'gateway_payment_intent_id', 'amount', 'fee_amount',
                                'invoice', 'receipt', 'purchase'})
    #: What a person wrote to say wait. Leaving one for released moves no money, so it is let through on a
    #: settled Cash too: posting a planned one releases it, and a hold has its way out (Bill, Q826, Q827).
    WAITING = frozenset({PLANNED, NO_JOURNAL, SIGNOFF_REQUEST})
    #: Whose money it is and what kind, which the application copied when it was made: moved while one
    #: stands, one customer's invoice is paid by another's cash, or a write-off reads as money.
    APPLIED_AS = frozenset({'customer', 'vendor', 'method'})
    #: A journalized Cash is locked (Bill, 2026-11-05): the journal holds its money. Only what
    #: the bank reconciliation and the comments add may change; everything else moves through its
    #: commands (unjournalize, refund). The form reads dt_journaled the same way (useRecordForm).
    AFTER_JOURNAL = frozenset({'reconciled', 'dt_reconciliation', 'comments', 'metadata',
                               'config', 'refs', 'keywords'})

    #: The card references of a Cash: its processor, the processor's transaction ids and what it answered. Only a card
    #: payment taken through WebClerk writes them (cash_commands: pay and what settles it), and it writes the record
    #: itself, never through a save. With them, the card's last four digits and authorization code (refs.card).
    CARD_REFERENCES = ('gateway', 'gateway_transaction_id', 'gateway_payment_intent_id', 'gateway_response')

    def _refuse_typed_card_references(self, ctx: HookContext) -> None:
        """No save sets a Cash's card references: not a new Cash, a change to one, nor a bundle row (Bill, Q866: "No").
        Typed in, a Cash would read as a card payment WebClerk took, and Refund card would ask the processor to send
        back a transaction this system never made (scrub-gateway S7)."""
        def said(field, value):        # an empty gateway is manual, and an empty reference is none
            return (value or 'manual') if field == 'gateway' else (value or '')
        typed = [f for f in self.CARD_REFERENCES if said(f, getattr(ctx.obj, f, None)) != said(f, ctx.was.get(f))]
        if ((ctx.obj.refs or {}).get('card') or {}) != ((ctx.was.get('refs') or {}).get('card') or {}):
            typed.append('refs.card')      # kept from a change by save.py; a new Cash, or one unlocked, reaches here
        if typed:
            raise Refused(400, 'card_reference_typed',
                          f'Not saved, and nothing was changed. {", ".join(typed)}: a Cash\'s card references are written only '
                          f'when a card is charged through WebClerk, because Refund card sends money back by them. For a payment '
                          f'taken elsewhere (another terminal, the processor\'s own page), leave gateway at manual and put the '
                          f'processor\'s reference in {reversal.OUTSIDE_REFERENCE}.',
                          {'fields': typed, 'put_it_in': reversal.OUTSIDE_REFERENCE})

    def _refuse_a_typed_gateway_status(self, ctx: HookContext) -> None:
        """No save puts a Cash at a status that says a card processor's answer is awaited (ended.UNSETTLED): pay and
        refund write those on the record themselves, and only their own commands settle them. Typed on a payment no
        card was charged for, it stranded the record: Settle charge found no charge, and void, cancel and a change of
        status were each refused for the charge in doubt (browser walk 2026-12-30, defect 25)."""
        said = reversal.word(ctx.obj.status)
        if said not in ended.UNSETTLED or said == reversal.word(ctx.was.get('status')) or 'status' in ctx.servers:
            return
        raise Refused(400, 'gateway_status_typed',
                      f'Not saved, and nothing was changed. Status {said} is written by WebClerk itself, when a card is charged or '
                      f'refunded through it and the card processor has not answered; a person does not set it. '
                      f'{ended.ENTERED_BY_HAND}', {'field': 'status', 'status': said})

    @staticmethod
    def _settled(obj) -> bool:
        """A pay has claimed it (processing, token or not), the gateway knows it, or the
        cash door has applied it."""
        from apps.transactions.services.cash import cash_door
        stored = type(obj).objects.filter(pk=obj.pk).values(
            'gateway_transaction_id', 'status', 'purpose').first() or {}
        return (bool(stored.get('gateway_transaction_id'))
                or stored.get('status') in ('processing', 'charge-unknown')
                or stored.get('purpose') == 'payment'
                or bool(cash_door._applications(cash=obj)))

    @staticmethod
    def _standing(obj) -> list:
        """Its applications that still count: applied and not fully taken back, or queued to apply."""
        from apps.transactions.services.cash import cash_door
        return [p for p in cash_door._applications(cash=obj)
                if (p.changes or {}).get('state') == 'pending' or cash_door.live(p)]

    @staticmethod
    def _is_adjustment(cash) -> bool:
        from apps.transactions.services.cash.cash_pending import ADJUSTMENT_METHODS
        return (cash.method or '') in ADJUSTMENT_METHODS

    def _let_go(self, ctx: HookContext) -> frozenset:
        """{'status'} when this save only takes the Cash from waiting to released (WAITING)."""
        was = str(ctx.was.get('status') or '').strip().lower()
        return frozenset({'status'}) if was in self.WAITING and ctx.obj.status == 'released' else frozenset()

    def before_delete(self, ctx: HookContext) -> None:
        """Deleting a Cash takes its money off what it paid (cash_door), so a document locked by hand is unlocked
        first, as for an unapply (Q820)."""
        from apps.transactions.services.cash.unapply_commands import refuse_a_locked_document
        for application in self._standing(ctx.obj):
            refuse_a_locked_document(ctx, application)

    def before_save(self, ctx: HookContext) -> None:
        # The party comes from the document when the save names only the document, so a Cash is
        # scoped like its invoice or receipt from its first save (Bill, 2026-09-26: fully populated).
        from apps.transactions.models import Invoice, Receipt
        if ctx.obj.invoice_id and not ctx.obj.customer_id:
            ctx.obj.customer_id = Invoice.objects.filter(pk=ctx.obj.invoice_id).values_list(
                'customer_id', flat=True).first()
        if ctx.obj.receipt_id and not ctx.obj.vendor_id:
            ctx.obj.vendor_id = Receipt.objects.filter(pk=ctx.obj.receipt_id).values_list(
                'vendor_id', flat=True).first()
        if ctx.actor.is_guarded:
            from apps.core.services.record_serialize import visible_queryset
            for field, model_key in self.DOCUMENTS:
                target = getattr(ctx.obj, field, None)
                if field in ctx.changed or f'{field[:-3]}' in ctx.changed:
                    if target and not visible_queryset(model_key, actor=ctx.actor)[1] \
                            .filter(pk=target).exists():
                        raise Refused(404, 'not_found', f'{model_key} {target} not found',
                                      {'field': field, 'id': target})
        if 'reconciled' in ctx.changed and ctx.obj.reconciled and self._is_adjustment(ctx.obj):
            raise Refused(400, 'not_a_bank_item',
                          f'Cash {ctx.obj.pk} is a {ctx.obj.method}: an adjustment, not money that reached the bank. '
                          f'It is never reconciled; reconcile the cash it adjusts.', {'method': ctx.obj.method})
        if ctx.is_update and 'status' in ctx.changed and ended.is_ended(ctx.obj):
            reversal.refuse(ctx.obj, reversal.word(ctx.obj.status))
        if ctx.is_update and ctx.obj.dt_journaled and (ctx.changed - self.AFTER_JOURNAL):
            locked = sorted(ctx.changed - self.AFTER_JOURNAL)
            raise Refused(409, 'journalized',
                          f'Cash {ctx.obj.pk} is journalized: {", ".join(locked)} cannot change. '
                          f'Reconciliation and comments can; anything else needs unjournalize first (an admin).',
                          {'fields': locked, 'dt_journaled': ctx.obj.dt_journaled})
        moved = sorted(ctx.changed & self.APPLIED_AS) if ctx.is_update else []
        standing = self._standing(ctx.obj) if moved else []
        if standing:
            on = ', '.join(sorted({f"{'receipt' if c.get('receipt_id') else 'invoice'} {c.get('receipt_id') or c.get('invoice_id')}"
                                   for c in (p.changes or {} for p in standing)}))
            raise Refused(409, 'cash_applied',
                          f'Cash {ctx.obj.pk} is applied to {on}: its {", ".join(moved)} cannot change while it is. '
                          f'Unapply it first, change it, and apply it again.',
                          {'fields': moved, 'applications': [p.pk for p in standing]})
        # A cancel is no edit of what moved: it takes the money back off what it paid (services/ended.py says when it may).
        # Set back, one that no card was charged for holds its money again, on account.
        manual = (ctx.obj.gateway or 'manual') == 'manual'
        ends = (frozenset({'status'}) if ended.is_ended(ctx.obj) or (manual and reversal.word(ctx.was.get('status')) in reversal.NEGATING)
                else frozenset())
        settled = ctx.changed & self.SETTLED_FIELDS - self._let_go(ctx) - ends
        if ctx.is_update and settled and self._settled(ctx.obj):
            card = reversal.by_card(ctx.obj) or ctx.obj.purpose == 'connection-payservice'
            how = ('To send the money back to the card, choose Workflow, Refund card; to pay a different document with it, Unapply it and apply it there.'
                   if card and not reversal.settled_by_hand(ctx.obj) else
                   f'Its charge was settled by hand: to send the money back, {reversal.AT_THE_PROCESSOR}; to pay a different document with it, '
                   f'Unapply it and apply it there.' if card else 'To pay a different document with it, Unapply it and apply it there; to take it back, cancel or delete it.')
            # Said as it is now (browser pass m21, defect 20): one whose applications were all taken back was told
            # "it has been applied" and to Unapply it, and so was a payment that never was.
            from apps.transactions.services.cash import cash_door
            why = ('its card was charged' if card else 'it has been applied' if self._standing(ctx.obj) else
                   'it was applied and then unapplied' if cash_door._applications(cash=ctx.obj) else 'it is a payment received')
            if not card and not self._standing(ctx.obj):
                how = 'To pay a document with it, apply it there (Apply Cash); to take it back, cancel or delete it.'
            raise Refused(409, 'cash_settled',
                          f'Not saved, and nothing was changed. Cash {ctx.obj.ida or ctx.obj.pk} is settled: '
                          f'{why}, so its {", ".join(sorted(settled))} '
                          f'cannot be changed by a save. {how}',
                          {'fields': sorted(settled)})
        self._refuse_typed_card_references(ctx)
        self._refuse_a_typed_gateway_status(ctx)
        if getattr(ctx.obj, 'purpose', None) == 'connection-payservice':
            # A fully populated record except the money: amount and fee arrive only through pay,
            # held in metadata.payservice until the gateway succeeds (Bill, 2026-09-26).
            if ctx.obj.amount or ctx.obj.fee_amount:
                raise Refused(400, 'payservice_cash',
                              'A connection-payservice Cash carries no amount of its own; the pay '
                              'command holds it until the gateway answers.', {'amount': str(ctx.obj.amount)})
            if ctx.obj.status not in ('', None, 'new', 'pending') or ctx.obj.gateway_transaction_id:
                raise Refused(400, 'payservice_cash',
                              'A connection-payservice Cash moves nothing until its pay; charge it '
                              'with POST /wcapi/cash/<id>/pay/.', {'status': ctx.obj.status})


class StatementLineBehaviour(ModelBehaviour):
    """A bank statement row matches money: a line naming a discount, write-off, small-balance or
    FX Cash is refused — an adjustment never reached the bank (plan 102, 2026-11-06)."""

    def before_save(self, ctx: HookContext) -> None:
        if 'cash_id' in ctx.changed and ctx.obj.cash_id:
            from apps.transactions.models import Cash
            cash = Cash.objects.filter(pk=ctx.obj.cash_id).first()
            if cash and CashBehaviour._is_adjustment(cash):
                raise Refused(400, 'not_a_bank_item',
                              f'Cash {cash.pk} is a {cash.method}: an adjustment, not money that reached the bank. '
                              f'A statement line names the cash it adjusts.', {'cash_id': cash.pk, 'method': cash.method})


class ReceiptBehaviour(LockableBehaviour):
    """A receipt may take more than its purchase line has left: a vendor's over-shipment is
    accepted and Alice is told (Bill, 2026-09-27, "accept and flag"). So a receipt carries no
    transfer check; after the save, each purchase line received past its active is flagged.
    It takes its vendor's terms and bill-to like every document (party_fill), and one locked by
    hand refuses what an invoice's lock stops (LockableBehaviour). One that is journalized is reversed and
    not ended (Q834, services/reversal.py); one that is not gives its goods back (services/ended.py)."""
    MADE_IN_NEEDS = ('customer', 'vendor')

    SIGNALS = {'_totals_preview': dict, '_party_from': dict}

    def before_save(self, ctx: HookContext) -> None:
        reversal.before(ctx)
        take_party(ctx)
        take_party_from(ctx)

    def after_save(self, ctx: HookContext) -> None:
        # No message about the status (Bill, 2026-11-26: "Let's leave the status without a
        # prompt or messages. Alice can watch these changes and coach users.")
        release_when_received(ctx.obj)
        flag_over_receipts(ctx.obj)
        check_preview(ctx)

    def judge_stored(self, ctx: HookContext) -> None:
        reversal.refuse_moved(ctx)
        reversal.refuse_hidden(ctx)
        reversal.refuse_ended(ctx)
        reversal.refuse_ended_source(ctx)


#: The statuses a receipt leaves on its own when goods arrive: the one convert writes and none.
#: A status the person set (approved, on-hold, ...) is theirs and stays.
RELEASED_WHEN_RECEIVED_FROM = ('planned', 'new', '')


def release_when_received(receipt) -> bool:
    """A receipt that has received goods reads 'released' (Bill, 2026-11-26: "Released when
    received"). Saving a receipt receives its goods (readme 108, R1), so 'planned' said nothing:
    it was convert's default. Paying it in full then sets 'paid' (totals_compute.settle_paid_status,
    Bill 2026-11-27); the partial state is its totals.cash_state."""
    if not awaits_release(receipt):
        return False
    receipt.status = 'released'
    receipt.save(update_fields=['status', 'dt_modified', 'version'])
    return True


def awaits_release(receipt) -> bool:
    """Received goods, still planned or blank, not journalized: the one test the save hook and
    the one-off move of older receipts (release_received_receipts) both ask."""
    from apps.transactions.models import ReceiptLine
    if (receipt.status or '') not in RELEASED_WHEN_RECEIVED_FROM or getattr(receipt, 'dt_journaled', 0):
        return False
    return any(float((q or {}).get('active') or 0) != 0 for q in
               ReceiptLine.objects.filter(receipt_id=receipt.pk).values_list('quantity', flat=True))


def flag_over_receipts(receipt) -> None:
    """Each purchase line this receipt received past what was ordered is flagged to Alice. Run
    after a receipt save and after its receive command (which moves the received quantities)."""
    from apps.transactions.models import PurchaseLine, ReceiptLine
    from apps.transactions.services.line_parent import children_active_sum
    parents = set(ReceiptLine.objects.filter(receipt_id=receipt.pk, parent_line_id__isnull=False)
                  .values_list('parent_line_id', flat=True))
    for pol in PurchaseLine.objects.filter(pk__in=parents):
        active = float((pol.quantity or {}).get('active') or 0)
        received = float(children_active_sum(pol) or 0)
        if received > active + 1e-9:
            _flag_over_receipt(receipt, pol, active, received)


def _flag_over_receipt(receipt, pol, ordered: float, received: float) -> None:
    """One Alice to-do per purchase line and received total: a re-save of the same receipt
    does not repeat it; a further receipt against the line does."""
    from apps.ai_assistant.services.notes import create_note, open_alice_actions
    if open_alice_actions('action_required', purchase_line_id=pol.pk, received=received).exists():
        return
    create_note('pending', role='action_required', parent_model='receipt',
                name=f'Over-received: purchase {pol.purchase_id} line {pol.pk} ordered {ordered:g}, '
                     f'received {received:g}',
                details={'kind': 'over-receipt', 'receipt_id': receipt.pk,
                         'purchase_id': pol.purchase_id, 'purchase_line_id': pol.pk,
                         'ordered': ordered, 'received': received,
                         'over': round(received - ordered, 6)})


class LineBehaviour(ModelBehaviour):
    """A line is not a record of its own: it is made, changed and deleted only through its
    document's ``lines`` (Bill, 2026-10-07: "We should block line record changes"). One door
    for a line, so the rules on lines (save_line_processing) cannot be gone around."""

    def __init__(self, document_fk: str):
        # Kept so `new` reaches the hook below and is told where lines are made, rather than
        # refused as "takes no values" (it took the document's id until 2026-10-07).
        self.NEW_REQUIRES = (document_fk,)
        self.document_fk = document_fk

    def hook(self, moment: str, ctx: HookContext) -> None:
        if moment == 'before' and ctx.verb in ('save', 'delete'):
            doc_key = self.document_fk[:-3]
            raise Refused(405, 'line_through_document',
                          f'A {ctx.model_key} changes only through its {doc_key}: '
                          f'PUT /wcapi/{doc_key}/<id>/ with "lines": [...] (a removed line '
                          f'carries "_delete": true).',
                          {'model_name': ctx.model_key, 'document': doc_key})
        super().hook(moment, ctx)


#: Each line model and the document it belongs to.
LINE_DOCUMENTS = {'invoice_line': 'invoice_id', 'order_line': 'order_id', 'quote_line': 'quote_id',
                  'purchase_line': 'purchase_id', 'receipt_line': 'receipt_id',
                  'workorder_line': 'workorder_id', 'requisition_line': 'requisition_id'}


def register_documents() -> None:
    for key, fk in LINE_DOCUMENTS.items():
        register(key, LineBehaviour(fk))
    for key in ('quote', 'requisition'):   # a requisition releases like a document (2026-11-06)
        register(key, DocumentBehaviour())
    register('order', OrderBehaviour())
    register('purchase', PurchaseBehaviour())
    register('workorder', WorkOrderBehaviour())
    register('invoice', InvoiceBehaviour())
    register('cash', CashBehaviour())
    register('statement_line', StatementLineBehaviour())
    register('receipt', ReceiptBehaviour())
