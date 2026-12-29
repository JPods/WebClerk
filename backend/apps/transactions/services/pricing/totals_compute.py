"""Transaction totals recalculation service.

The core totals engine — called after any line change to keep header
totals consistent. Works with all transaction types (quote, order,
invoice, purchase, workorder).

All calculations are server-side authoritative (Axiom: backend is source of truth).
Output validated against TransactionTotals Pydantic schema (PJPV Layer 1).

See: readmes/topics/transactions/transactions-totals.md
"""
import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional

from django.core.exceptions import ValidationError
from django.db import transaction

logger = logging.getLogger(__name__)


def _validate_totals(totals: Dict[str, Any]) -> Dict[str, Any]:
    """Validate totals dict against TransactionTotals Pydantic schema.

    Fail-hard: if the schema rejects the data, the save fails. If we fail,
    we fix. Soft fallbacks hide problems — hard failures surface them.
    Promoted from fail-open 2026-08-23.
    """
    from common.schemas.transaction_envelopes import TransactionTotals
    validated = TransactionTotals(**totals)
    return validated.model_dump()


from common.decimals import safe_decimal as _d  # noqa: E302


# ---------------------------------------------------------------------------
# Model resolution helpers
# ---------------------------------------------------------------------------

#: What settles a document; read from its applications, never carried forward.
SETTLEMENT_KEYS = ('received', 'adjusted', 'paid')


def _settlement(header, model_name: str):
    """(received, adjusted, settled) for a header, from the journal.

    The applications (cash-application / cash-application-receipt Pendings) are the record:
    received, adjusted and paid are read from them, never carried forward from the stored
    totals — a stored number that went wrong once stayed wrong through every recalculation
    (wc_demo invoices 75, 96–101: 734.00 applied, received 0.00; Fable fix #2). AP settles
    with ``paid`` where AR settles with ``received``. A header not yet saved has none.
    Other documents (order deposits: L2 M-2) keep their stored values until their own fix.
    """
    pk = getattr(header, 'pk', None)
    stored = getattr(header, 'totals', None) or {}
    if model_name == 'invoice':
        if not pk:
            return Decimal(0), Decimal(0), Decimal(0)
        from apps.transactions.services.cash.cash_pending import _applied_split
        received, adjusted = _applied_split(invoice_id=pk)
        return received, adjusted, received
    if model_name == 'receipt':
        adjusted = _d(stored.get('adjusted', 0))
        if not pk:
            return Decimal(0), adjusted, Decimal(0)
        from apps.transactions.services.cash.cash_pending_receipt import _applied
        paid = _applied(receipt_id=pk)
        return _d(stored.get('received', 0)), adjusted, paid
    received = _d(stored.get('received', 0))
    return received, _d(stored.get('adjusted', 0)), received


def balance_of(total, settled, adjusted=0) -> Decimal:
    """What is still owed on a document: total − settled − adjusted. The one formula
    (readme 111): compute_totals, update_received, update_paid, the Receipt model and the
    payable's status all call it. ``settled`` is received (AR) or paid (AP)."""
    return _d(_d(total) - _d(settled) - _d(adjusted))


def _resolve_header_and_lines(transaction_id: int, model_name: str):
    """Load the header and its lines. Returns (header, lines_queryset).

    Handles all transaction types via the model registry.
    """
    from apps.core.constants.model_registry import get_model_meta

    meta = get_model_meta(model_name)
    if not meta:
        raise ValueError(f"Unknown model: {model_name}")

    HeaderModel = meta.import_model()
    try:
        # Locked: settlement is read from the journal below, and an application that
        # commits between that read and this save would otherwise be overwritten.
        header = HeaderModel.objects.select_for_update().get(pk=transaction_id)
    except HeaderModel.DoesNotExist:
        raise ValueError(f"{model_name} #{transaction_id} not found")

    if not hasattr(header, 'lines'):
        raise ValueError(f"{model_name} #{transaction_id} has no lines relation")

    return header, header.lines.all()


def is_sell_side(model_name: str) -> bool:
    """Determine if this is a sell-side transaction (has price envelope on lines).

    Single source of truth for sell-side detection by model name.
    Sell-side = quote, order, invoice (and their line variants).
    Exec-side = purchase, workorder, receipt (no price envelope).

    For line-level detection on a model instance, prefer:
        hasattr(line, 'price')
    which is always accurate since BaseSellLineModel defines the price field.
    """
    from apps.transactions.models.base_line_model import _normalize_line_kind
    kind = _normalize_line_kind(model_name)
    return kind in ('quote', 'order', 'invoice')



# ---------------------------------------------------------------------------
# recalculate_totals — the core function
# ---------------------------------------------------------------------------

def recalculate_totals(
    transaction_id: int,
    model_name: str,
) -> Dict[str, Any]:
    """Recalculate all totals for a transaction header.

    Called after any line change (add, update, delete).

    Steps:
      1. Load all lines for the transaction
      2. For each line: compute extended price/cost, sum tax, sum shipping
      3. Calculate header totals: subtotal, tax, shipping, total, margin
      4. Update header: totals JSON, total and balance (denormalized decimals)
      5. Return the computed totals

    Works for both sell-side (quote/order/invoice) and exec-side
    (purchase/workorder) transactions.
    """
    with transaction.atomic():
        return _recalculate_locked(transaction_id, model_name)


def _recalculate_locked(transaction_id: int, model_name: str) -> Dict[str, Any]:
    header, lines = _resolve_header_and_lines(transaction_id, model_name)
    old = getattr(header, 'totals', None) or {}
    old_total = old.get('total', 0)
    was_state = _was_cash_state(dict(old), model_name)
    old_settled = tuple(_d(old.get(k, 0)) for k in SETTLEMENT_KEYS)
    computed = compute_totals(header, lines, model_name)
    totals = computed['totals']
    tax_decisions = computed['tax_decisions']

    # ── Tax audit trail ─────────────────────────────────────────────
    if tax_decisions:
        meta = getattr(header, 'metadata', None) or {}
        if not isinstance(meta, dict):
            meta = {}
        meta['tax_decisions'] = {
            'dt': datetime.now(timezone.utc).isoformat(),
            'exempt': computed['is_exempt'],
            'header_rate': computed['header_rate'],
            'jurisdiction': computed['jurisdiction'],
            'lines': tax_decisions,
        }
        header.metadata = meta

    # ── Landed-cost audit trail: which basis each component used, and why ──
    if computed['landed_decisions']:
        meta = getattr(header, 'metadata', None) or {}
        if not isinstance(meta, dict):
            meta = {}
        meta['landed_decisions'] = {
            'dt': datetime.now(timezone.utc).isoformat(),
            'components': computed['landed_decisions'],
        }
        header.metadata = meta

    # ── Validate against Pydantic schema (PJPV Layer 1) ─────────
    totals = _validate_totals(totals)

    # ── Commission: computed here from each line's totals, never taken from the payload
    #    (readme 111). The document's is the sum of its lines'. ──
    from apps.transactions.services.pricing.commission_compute import (
        settle_line_commission, sum_header_commission)
    line_list = list(lines)
    header_accrued = bool((getattr(header, 'commission', None) or {}).get('accrued'))
    line_commission = {}
    if hasattr(header, 'commission') and not header_accrued:
        for line in line_list:
            if not getattr(line, 'is_active', True):
                continue
            settled = settle_line_commission(getattr(line, 'commission', None),
                                             computed['line_totals'].get(line.pk) or line.totals)
            line_commission[line.pk] = settled if settled is not None else getattr(line, 'commission', None)

    # ── Persist to header ──────────────────────────────────────────
    header.totals = totals

    update_fields = ['totals']
    header_commission = sum_header_commission(getattr(header, 'commission', None),
                                              line_commission.values()) if line_commission else None
    if header_commission is not None and header_commission != header.commission:
        header.commission = header_commission
        update_fields.append('commission')
    if tax_decisions or computed['landed_decisions']:
        update_fields.append('metadata')
    # Paid sets the status wherever the figure is recomputed, not only when cash moves: a line
    # edit that leaves a paid document owing returns it to released, one that settles it sets paid
    # (the lead, 2026-11-27, on Bill's ruling). Same rule, same quiet save.
    if model_name in ('invoice', 'receipt') and settle_paid_status(header, was_state, totals.get('cash_state') or ''):
        from apps.transactions.services.status_moves import system_status_move
        with system_status_move():
            header.save(update_fields=update_fields + ['status', 'dt_modified', 'version'])
    else:
        header.save(update_fields=update_fields)

    # ── Then each line's totals, on the line (after the header save, so a
    #    journalized document's lock stops both) — queryset update, no signals ──
    LineModel = lines.model if hasattr(lines, 'model') else None
    if LineModel is not None:
        for line in line_list:
            changed = {}
            new = computed['line_totals'].get(line.pk)
            if new is not None and new != (line.totals or {}):
                changed['totals'] = new
            comm = line_commission.get(line.pk)
            if comm is not None and comm != getattr(line, 'commission', None):
                changed['commission'] = comm
            if changed:
                LineModel.objects.filter(pk=line.pk).update(**changed)

    # A ledger echoes its primary record: rebuild whenever the total changes; when only
    # the settlement moved (a journal repair), re-spread it over the ledgers (Fable, fix #2).
    settled_moved = old_settled != tuple(_d(totals.get(k, 0)) for k in SETTLEMENT_KEYS)
    if _d(old_total) == _d(totals['total']) and settled_moved:
        from apps.accounts.services.ledger_balance import update_org_balances
        from apps.accounts.services.terms_ledger import allocate_paid, allocate_received
        if model_name == 'invoice':
            allocate_received(header)
            org = getattr(header, 'customer', None)
        elif model_name == 'receipt':
            allocate_paid(header)
            org = getattr(header, 'vendor', None)
        else:
            org = None
        if org is not None:
            update_org_balances(org)             # the org's balance and aging follow (Fable)
    if _d(old_total) != _d(totals['total']):
        if model_name == 'invoice':
            from apps.accounts.services.ledger_balance import rebuild_invoice_ledger
            rebuild_invoice_ledger(header)
        elif model_name == 'receipt':                       # AP works as AR does
            from apps.accounts.services.ledger_balance import on_receipt_save
            on_receipt_save(header)

    logger.info(
        "Recalculated totals for %s #%s: amount=%.2f tax=%.2f total=%.2f margin=%.1f%%",
        model_name, transaction_id, totals['amount'], totals['tax'],
        totals['total'], totals['margin_pc'],
    )

    return {
        'amount': totals['amount'],
        'tax': totals['tax'],
        'shipping': totals['shipping'],
        'finance_charge': totals['finance_charge'],
        'total': totals['total'],
        'balance': totals['balance'],
        'margin': totals['margin'],
        'margin_pc': totals['margin_pc'],
        'lines_recalculated': computed['lines_recalculated'],
    }


def landed_layer_cost(totals, qty) -> Optional[Dict[str, float]]:
    """A receipt line's per-unit layer cost from its computed totals — the one formula.

    The discounted unit plus each landed share ÷ qty, so what inventory is carried at
    equals what we owe the vendor. None when the line has no totals or no quantity yet.
    """
    qty = _d(qty or 0, places=6)
    if not isinstance(totals, dict) or not totals or not qty:
        return None
    shares = totals.get('landed') or {}
    cost = {k: float(_d(_d(shares.get(k, 0) or 0) / qty, places=4)) for k in LANDED_COMPONENTS}
    cost['unit_po'] = float(totals.get('discounted_unit', 0) or 0)
    return cost


def _customer_is_exempt(customer_id) -> bool:
    """A customer with a tax exempt code pays no tax on any line.

    Simplification (Bill, 2026-09-19): where exemption is common, the real answer is
    a tax service (a Connection), not a flag. This keeps the common case honest until then.
    """
    if not customer_id:
        return False
    from django.apps import apps as _apps
    fin = (_apps.get_model('orgs', 'OrgBase').objects.filter(pk=customer_id)
           .values_list('financial', flat=True).first()) or {}
    settings = ((fin.get('common') or {}).get('settings') or {})
    return bool(settings.get('tax_exempt') or settings.get('tax_exempt_id'))


def _tax_policy() -> Dict[str, bool]:
    """Company switches (Bill, 2026-09-19), both off by default:
    tax_on_shipping — tax a line's shipping share at the shipping rate;
    tax_on_costs    — tax purchases/costs (VAT-style). Off: no tax on costs at all.
    Company profile config.tax_policy = {"tax_on_shipping": bool, "tax_on_costs": bool}."""
    try:
        from django.apps import apps as _apps
        company = _apps.get_model('core', 'Setting').objects.filter(
            purpose='wc:company_profile').only('config').first()
        policy = ((company.config or {}).get('tax_policy') or {}) if company else {}
    except Exception:
        policy = {}
    return {'tax_on_shipping': bool(policy.get('tax_on_shipping', False)),
            'tax_on_costs': bool(policy.get('tax_on_costs', False))}


LINE_TOTAL_KEYS = ('amount', 'discount', 'taxable', 'tax', 'shipping', 'other',
                   'finance_charge', 'cost', 'margin', 'total')


def _allocate(total: Decimal, weights: List[Decimal]) -> List[Decimal]:
    """Split total into cents by weight; the last share takes the remainder so they add exactly."""
    n = len(weights)
    if n == 0 or total == 0:
        return [Decimal(0)] * n
    base = sum(weights, Decimal(0))
    if base == 0:
        weights, base = [Decimal(1)] * n, Decimal(n)
    shares, given = [], Decimal(0)
    for i, w in enumerate(weights):
        share = total - given if i == n - 1 else _d(total * w / base)
        shares.append(share)
        given += share
    return shares


LANDED_COMPONENTS = ('freight', 'duty', 'handling', 'vat')
LANDED_BASES = ('value', 'weight', 'quantity')
#: allocations.method.<comp> = 'manual': nothing spreads that charge; the person types each share.
MANUAL_BASIS = 'manual'
_TO_KG = {'kg': Decimal(1), 'g': Decimal('0.001'), 'lb': Decimal('0.45359237'),
          'lbs': Decimal('0.45359237'), 'oz': Decimal('0.028349523125')}


def _unit_weight_kg(line) -> Optional[Decimal]:
    """One unit's weight in kg from line.physical.weight = {value, unit}. None when absent."""
    weight = (getattr(line, 'physical', None) or {}).get('weight')
    if not isinstance(weight, dict):
        return None
    value = _d(weight.get('value', 0) or 0, places=6)
    if value <= 0:
        return None
    unit = (weight.get('unit') or '').strip().lower()
    if unit not in _TO_KG:
        raise ValidationError(
            f"{_line_label(line)}: weight unit '{unit}' is not one of {', '.join(sorted(_TO_KG))} — "
            "set it before spreading by weight.")
    return value * _TO_KG[unit]


def _line_label(line) -> str:
    return f"line {getattr(line, 'line_number', None) or getattr(line, 'pk', None) or '?'}"


def spread_landed(comp: str, total: Decimal, basis: str, goods, amounts):
    """Spread one charge over a receipt's product lines by ``basis`` in exact cents — the only
    landed-cost spreader, run by the receipt's spread command (landed_spread.py), never by a
    save (Bill, 2026-11-25). ``goods`` is [(line, qty), ...]; ``amounts`` maps id(line) to the
    line's amount. Returns (shares in goods order, decision) — the decision is the audit record
    of what was done and why."""
    if basis not in LANDED_BASES:
        raise ValidationError(f"allocations.method.{comp} is '{basis}'; use one of {', '.join(LANDED_BASES)}.")
    used, reason = basis, ''
    if basis == 'weight':
        kgs = [(g, _unit_weight_kg(g[0])) for g in goods]
        missing = [_line_label(g[0]) for g, kg in kgs if kg is None]
        if missing:
            used, reason = 'value', f"no weight on {', '.join(missing)}"
    if used == 'weight':
        weights = [g[1] * kg for g, kg in kgs]
    elif used == 'quantity':
        weights = [g[1] for g in goods]
    else:
        weights = [amounts[id(g[0])] for g in goods]
    shares = _allocate(total, weights) if goods else []
    if total and not goods:
        reason = 'no product lines yet — nothing to carry it'
    decision = {'component': comp, 'amount': float(total), 'basis': basis, 'basis_used': used,
                'reason': reason}
    return shares, decision


def receipt_unallocated(receipt, lines) -> Dict[str, Decimal]:
    """Each of a receipt's charges less what its product lines carry of it — the one formula the
    totals, the journal and the spread command share."""
    alloc = getattr(receipt, 'allocations', None) or {}
    goods = [l for l in lines if getattr(l, 'is_active', True)
             and (getattr(l, 'line_type', 'product') or 'product') == 'product']
    return {comp: _d(alloc.get(comp, 0) or 0) - sum((line_landed(l, comp) for l in goods), Decimal(0))
            for comp in LANDED_COMPONENTS}


def line_landed(line, comp: str) -> Decimal:
    """A line's share of one charge: cost.landed.<comp>, as the user or the spread left it."""
    return _d(((getattr(line, 'cost', None) or {}).get('landed') or {}).get(comp, 0) or 0)


def _discounted_unit(unit: Decimal, qty: Decimal, pct: Decimal, flat: Decimal, places: int) -> Decimal:
    """The customer's discounted unit price, in the price's precision (Bill: discounted unit first).

    When a line has both a percent and a dollar discount, the larger one applies (Bill,
    2026-09-19). The dollar discount is for the whole line, so per unit it is flat ÷ qty."""
    by_pct = unit * pct / 100
    by_flat = (flat / qty) if qty else Decimal(0)
    return _d(unit - max(by_pct, by_flat, Decimal(0)), places=places)


def compute_totals(header, lines, model_name: str) -> Dict[str, Any]:
    """The one totals calculation. Pure: reads header and lines, writes nothing.

    Bill's line model (2026-09-19): most actions happen on the line, and every
    document number is the sum of the same number on its lines:
        header totals.X = Σ line totals.X
    The customer's discounted unit comes first; the line amount is qty × that unit,
    and the line's discount is derived (gross − amount), so every line ties. The gap
    to an exact percentage is a rounding difference.

    Document-level inputs in header ``allocations`` are spread over the lines:
    discount_percent / discount_amount (by the lines' amounts, as a per-unit
    reduction), shipping and other (exact cents, last line takes the remainder).

    ``header`` and each line may be a model instance or any object with the same
    attributes (the pre-save verifier passes unsaved payload data).

    Returns {'totals', 'line_totals': {pk: {...}}, 'tax_decisions', 'is_exempt',
    'header_rate', 'jurisdiction', 'lines_recalculated'}. ``totals`` is not validated.
    """
    from apps.transactions.services.ended import is_worth_nothing
    is_sell = is_sell_side(model_name)
    # An inactive line is not part of the document (recheck 2). There is no deleted
    # line: a deleted line is gone (Bill, 2026-09-22).
    lines = [l for l in lines if getattr(l, 'is_active', True)]

    finance = getattr(header, 'finance', None) or {}
    # Every tax rate is a percent, stored, typed and answered: 8.25 is 8.25% and 1 is 1% (Bill, Q556).
    header_tax_rate = _d(finance.get('sales_tax_rate', 0), places=6)
    tax_envelope = getattr(header, 'tax', None) or {}
    is_exempt = bool(tax_envelope.get('exempt_code') or finance.get('tax_exempt_id') or finance.get('tax_exempt'))
    if not is_exempt:
        is_exempt = _customer_is_exempt(getattr(header, 'customer_id', None))
    tax_jurisdiction_name = finance.get('sales_tax_name', '')
    shipping_tax_rate = _d(tax_envelope.get('shipping', 0) or finance.get('tax_on_shipping_rate', 0), places=6)
    policy = _tax_policy()
    if is_exempt or not policy['tax_on_shipping']:
        shipping_tax_rate = Decimal(0)

    alloc = getattr(header, 'allocations', None) or {}
    doc_pct = _d(alloc.get('discount_percent', 0), places=6)
    doc_amt = _d(alloc.get('discount_amount', 0))
    doc_shipping = _d(alloc.get('shipping', 0))
    doc_other = _d(alloc.get('other', 0))
    # A receipt's landed costs are its document allocations — the AP mirror of
    # shipping and other on a sell document. Each line carries the share it was given
    # (cost.landed); what no line carries is totals.unallocated, still owed (Bill, 2026-11-25).
    landed = {}
    if model_name == 'receipt':
        landed = {k: _d(alloc.get(k, 0) or 0) for k in LANDED_COMPONENTS}

    def num(env, key, places=2):
        return _d((env or {}).get(key, 0) or 0, places=places)

    # ── Pass 1: each product line's discounted unit before the document discount ──
    goods = []   # (line, qty, unit, line_unit, places) for product lines
    for line in lines:
        if (getattr(line, 'line_type', 'product') or 'product') != 'product':
            continue
        qty = num(getattr(line, 'quantity', None), 'active', places=6)
        env = (getattr(line, 'price', None) if is_sell else getattr(line, 'cost', None)) or {}
        places = int(env.get('precision', 2) or 2)
        unit = num(env, 'unit', places=6)
        line_unit = _discounted_unit(unit, qty, num(env, 'discount_percent', 6),
                                     num(env, 'discount_amount'), places)
        goods.append((line, qty, unit, line_unit, places))
    # A fixed order, so the remainder always lands on the same line (recheck 2).
    goods.sort(key=lambda g: (getattr(g[0], 'line_number', 0) or 0, getattr(g[0], 'pk', 0) or 0))

    # Document allocations spread over the product lines; with none, they had nowhere to
    # go and silently vanished from the totals (defect B1). Bill, 2026-09-23: refuse the
    # save, and say which allocation needs a product line to carry it.
    if not goods:
        stranded = [name for name, value in (
            ('discount_percent', doc_pct), ('discount_amount', doc_amt),
            ('shipping', doc_shipping), ('other', doc_other), *landed.items()) if value]
        if stranded:
            from apps.core.services.door import Refused
            raise Refused(
                400, 'allocations_without_product_line',
                f"This {model_name} has {', '.join(stranded)} but no product line to carry "
                f"{'it' if len(stranded) == 1 else 'them'}. Add a product line, or clear "
                f"{'that allocation' if len(stranded) == 1 else 'those allocations'}.",
                {'model_name': model_name, 'allocations': stranded})

    # ── The document discount, as a per-unit reduction ────────────────────
    doc_share = {}
    if is_sell and goods and (doc_pct or doc_amt):
        pre = [_d(q * lu) for (_, q, _, lu, _) in goods]
        # Both set: the larger discount applies (Bill, 2026-09-19).
        if doc_amt and doc_amt >= _d(sum(pre, Decimal(0)) * doc_pct / 100):
            doc_pct = Decimal(0)
            for (line, *_), share in zip(goods, _allocate(doc_amt, pre)):
                doc_share[id(line)] = share

    line_totals: Dict[Any, Dict[str, Any]] = {}
    tax_decisions: List[Dict[str, Any]] = []
    amounts = {}

    for line, qty, unit, line_unit, places in goods:
        if doc_pct:
            du = _d(line_unit * (1 - doc_pct / 100), places=places)
        elif id(line) in doc_share and qty:
            du = _d(line_unit - doc_share[id(line)] / qty, places=places)
        else:
            du = line_unit
        amount = _d(qty * du)
        gross = _d(qty * unit)
        amounts[id(line)] = amount

        cost_env = getattr(line, 'cost', None) or {}
        cplaces = int(cost_env.get('precision', 2) or 2)
        cost_unit = _discounted_unit(num(cost_env, 'unit', 6), qty, num(cost_env, 'discount_percent', 6),
                                     num(cost_env, 'discount_amount'), cplaces)
        cost = _d(qty * cost_unit) if is_sell else amount

        # The line's tax rate: typed on the line, else exempt / non-taxable 0, else the header's
        line_tax_env = getattr(line, 'tax', None) or {}
        typed = num(line_tax_env, 'sales_rate', 6)
        source = line_tax_env.get('rate_source')
        tax_code = (cost_env.get('tax_code', '') or '').upper()
        # An exempt customer is exempt on every line — a rate typed on a line does not
        # override the exemption (defect B-4: the typed rate was checked first).
        if is_exempt:
            rate, source = Decimal(0), 'exempt'
        elif source == 'line':
            rate, source = typed, 'line'
        elif not is_sell and not policy['tax_on_costs']:
            rate, source = Decimal(0), 'costs-not-taxed'
        elif tax_code in ('EXEMPT', 'NONTAXABLE', 'NON-TAXABLE'):
            rate, source = Decimal(0), 'item-exempt'
        else:
            rate, source = header_tax_rate, 'header'

        line_totals[id(line)] = {
            'discounted_unit': float(du),
            'amount': amount,
            'discount': gross - amount if is_sell else Decimal(0),
            'taxable': amount if rate > 0 else Decimal(0),
            'tax_rate': float(rate),
            'rate_source': source,
            'tax': _d(amount * rate / 100),
            'shipping': num(cost_env, 'shipping') + num(cost_env, 'handling'),
            'other': Decimal(0),
            'finance_charge': Decimal(0),
            'cost': cost,
        }
        tax_decisions.append({'line_id': getattr(line, 'pk', None), 'rate': float(rate),
                              'taxable': float(amount if rate > 0 else 0),
                              'tax': float(_d(amount * rate / 100)), 'source': source,
                              'jurisdiction': tax_jurisdiction_name})

    # ── Document shipping (+ ship-via % of goods) and other: exact cents by amount ──
    goods_amount = sum(amounts.values(), Decimal(0))
    shipping_to_spread = doc_shipping
    if is_sell:
        from apps.transactions.services.fulfillment.fulfillment_freight import percent_of_goods_shipping
        ship_charge = percent_of_goods_shipping(getattr(header, 'ship_via', '') or '', goods_amount)
        if ship_charge is not None:
            shipping_to_spread += _d(ship_charge)
    weights = [amounts[id(g[0])] for g in goods]
    for (line, *_), s_share, o_share in zip(goods, _allocate(shipping_to_spread, weights), _allocate(doc_other, weights)):
        lt = line_totals[id(line)]
        lt['shipping'] += s_share
        lt['other'] += o_share

    # ── A receipt's landed costs: each line carries the share it was given (cost.landed), freight
    #    into shipping, the rest into other. A save never spreads (Bill, 2026-11-25: a line's
    #    value changes that line only; the spread is a command on the receipt). ──
    landed_decisions: List[Dict[str, Any]] = []
    unallocated: Dict[str, Decimal] = {}
    if model_name == 'receipt':
        if alloc.get('method') is not None and not isinstance(alloc.get('method'), dict):
            raise ValidationError(
                "allocations.method names a basis for each landed cost, e.g. "
                "{'freight': 'weight', 'duty': 'value'} — not a single word.")
        for comp in LANDED_COMPONENTS:
            carried = Decimal(0)
            for line, *_ in goods:
                share = line_landed(line, comp)
                lt = line_totals[id(line)]
                lt.setdefault('landed', {})[comp] = float(share)
                lt['shipping' if comp == 'freight' else 'other'] += share
                carried += share
            unallocated[comp] = landed[comp] - carried

    # ── Non-product lines ─────────────────────────────────────────────
    for line in lines:
        lt_type = getattr(line, 'line_type', 'product') or 'product'
        if lt_type == 'product':
            continue
        qty = num(getattr(line, 'quantity', None), 'active', places=6)
        env = (getattr(line, 'price', None) if is_sell else getattr(line, 'cost', None)) or {}
        value = _d(qty * num(env, 'unit', 6))
        t = {k: Decimal(0) for k in LINE_TOTAL_KEYS}
        if lt_type == 'tax':
            t['tax'] = value
        elif lt_type == 'shipping':
            t['shipping'] = value
        elif lt_type == 'finance-charge':
            t['finance_charge'] = value
        elif lt_type == 'discount' and is_sell:
            # Only a settlement (cash) discount reaches here; a document discount lives in
            # allocations. One sign convention: it always reduces.
            t['amount'] = -abs(value)
            t['discount'] = abs(value)
        line_totals[id(line)] = t

    # ── Finish each line: tax on its shipping, margin, total ──────────
    for t in line_totals.values():
        for k in LINE_TOTAL_KEYS:
            t.setdefault(k, Decimal(0))
        if t['shipping'] and shipping_tax_rate:
            t['tax'] += _d(t['shipping'] * shipping_tax_rate / 100)
            t['taxable'] += t['shipping']
        t['margin'] = t['amount'] - t['cost'] if is_sell else Decimal(0)
        t['total'] = t['amount'] + t['tax'] + t['shipping'] + t['other'] + t['finance_charge']
    if is_worth_nothing(header, model_name):       # its shipping and charges too, which have no quantity to take off
        for t in line_totals.values():
            t.update(dict.fromkeys(LINE_TOTAL_KEYS, Decimal(0)))
        landed, unallocated = dict.fromkeys(landed, Decimal(0)), dict.fromkeys(unallocated, Decimal(0))

    # ── The document: Σ of its lines ──────────────────────────────────
    doc = {k: sum((t[k] for t in line_totals.values()), Decimal(0)) for k in LINE_TOTAL_KEYS}
    margin_pc = float(_d(doc['margin'] / doc['amount'] * 100)) if doc['amount'] > 0 else 0.0

    received, adjusted, settled = _settlement(header, model_name)
    balance = balance_of(doc['total'], settled, adjusted)
    state = ''
    if model_name in ('invoice', 'receipt'):
        # A receipt's too (it read '' here, wiping what update_paid wrote at every recompute).
        from apps.transactions.services.cash.cash_pending import cash_state
        state = cash_state(doc['total'], (received if model_name == 'invoice' else settled) + adjusted)

    totals = {k: float(v) for k, v in doc.items()}
    totals.update({'margin_pc': margin_pc, 'received': float(received), 'adjusted': float(adjusted),
                   'balance': float(balance), 'cash_state': state})
    if model_name == 'receipt':
        totals.update({k: float(v) for k, v in landed.items()})
        totals['paid'] = float(settled)
        # What the lines do not carry is still owed: it stays in the receipt's shipping, other,
        # total and balance, named apart, and posts to its charge's account at journalize.
        totals['unallocated'] = {k: float(v) for k, v in unallocated.items()}
        extra_ship, extra_other = unallocated.get('freight', Decimal(0)), sum(
            (v for k, v in unallocated.items() if k != 'freight'), Decimal(0))
        totals['shipping'] = float(doc['shipping'] + extra_ship)
        totals['other'] = float(doc['other'] + extra_other)
        totals['total'] = float(doc['total'] + extra_ship + extra_other)
        totals['balance'] = float(balance_of(doc['total'] + extra_ship + extra_other, settled, adjusted))

    by_pk = {}
    for line in lines:
        t = line_totals.get(id(line))
        if t is None:
            continue
        by_pk[getattr(line, 'pk', None)] = {k: (float(v) if isinstance(v, Decimal) else v) for k, v in t.items()}

    return {
        'totals': totals,
        'line_totals': by_pk,
        'tax_decisions': tax_decisions,
        'is_exempt': is_exempt,
        'header_rate': float(header_tax_rate),
        'jurisdiction': tax_jurisdiction_name,
        'landed_decisions': landed_decisions,
        'lines_recalculated': len(line_totals),
    }


# ---------------------------------------------------------------------------
# update_received — cash-side balance update (PJPV single engine)
# ---------------------------------------------------------------------------

#: The statuses payment in full may move on: none, new (what a document is born with, no person's word), planned, released (release, receiving, release
#: on post), open (what cash_door wrote on receipts until 2026-11-26). Planned is here by Bill's
#: ruling of 2026-11-27 ("paid"): full payment moves a planned invoice straight to paid. A part
#: payment leaves it planned, and the add-cash coaching of 2026-11-08 still says so.
#: partially-paid is not here: the system never writes it, so a document holding it was set so by
#: a person, like approved, on-hold, sent and complete.
PAID_FROM = ('', 'new', 'planned', 'released', 'open')


def settle_paid_status(header, was_state: Optional[str], now_state: str) -> bool:
    """Paid sets the status; the person may override it (Bill, 2026-11-27: "If we have paid an
    invoice, we should set its status to 'paid', but in company data, they should be able to set
    the status to whatever makes sense to them"). One rule for an invoice and a receipt, moved
    only when the figure crosses paid, so a status the person set is never overwritten: becoming
    paid moves a PAID_FROM status to 'paid'; no longer paid moves 'paid' back to 'released'. The
    system never writes partially-paid or open: the partial state is totals.cash_state. No message.
    Money, a credit or a write-off must have settled it: a total of 0.00 with nothing received owes nothing
    and was not paid. (A new invoice's total is worked out once before its lines are saved: it became paid
    at 0.00, then released when the lines came, though nobody released it.)
    Returns whether the status changed (the caller saves it with the totals)."""
    status = getattr(header, 'status', '') or ''
    totals = header.totals or {}
    settled = any(_d(totals.get(k, 0)) for k in ('received', 'paid', 'adjusted'))
    if now_state == 'paid' and was_state != 'paid' and settled and status in PAID_FROM:
        header.status = 'paid'
        return True
    if was_state == 'paid' and now_state != 'paid' and status == 'paid':
        header.status = 'released'
        return True
    return False


def _save_cash_side(header, status_moved: bool) -> None:
    if not status_moved:
        header.save(update_fields=['totals'])
        return
    from apps.transactions.services.status_moves import system_status_move
    with system_status_move():
        header.save(update_fields=['totals', 'status', 'dt_modified', 'version'])


def _was_cash_state(totals: Dict[str, Any], model_name: str) -> Optional[str]:
    """The paid state a header held before this change: its cash_state, or for a receipt saved
    before it carried one, its figures."""
    if totals.get('cash_state'):
        return totals['cash_state']
    if model_name != 'receipt' or 'paid' not in totals:
        return None
    from apps.transactions.services.cash.cash_pending import cash_state
    return cash_state(_d(totals.get('total', 0)), _d(totals.get('paid', 0)) + _d(totals.get('adjusted', 0)))


def update_received(
    header,
    new_received: Decimal,
    new_adjusted: Optional[Decimal] = None,
) -> Dict[str, Any]:
    """Update what has been received (money) and adjusted (write-offs, small balances,
    FX) on a transaction header, and recompute balance = total − received − adjusted.

    Called by cash_pending and signals after a cash entry is applied or unapplied.
    This is the ONLY function that should modify totals.received / adjusted /
    balance outside of recalculate_totals(). Does NOT re-sum lines.
    """
    new_received = _d(new_received)
    totals = getattr(header, 'totals', None) or {}
    adjusted = _d(totals.get('adjusted', 0)) if new_adjusted is None else _d(new_adjusted)
    total = _d(totals.get('total', 0))
    new_balance = balance_of(total, new_received, adjusted)

    from apps.transactions.services.cash.cash_pending import cash_state

    was_state = totals.get('cash_state')
    totals['received'] = float(new_received)
    totals['adjusted'] = float(adjusted)
    totals['balance'] = float(new_balance)
    totals['cash_state'] = cash_state(total, new_received + adjusted)
    totals = _validate_totals(totals)
    header.totals = totals

    _save_cash_side(header, settle_paid_status(header, was_state, totals['cash_state']))

    logger.info(
        "Updated received for %s #%s: received=%.2f adjusted=%.2f balance=%.2f",
        header._meta.model_name, header.pk, float(new_received), float(adjusted), float(new_balance),
    )

    return {
        'total': float(total),
        'received': float(new_received),
        'adjusted': float(adjusted),
        'balance': float(new_balance),
        'cash_state': totals['cash_state'],
    }


# ---------------------------------------------------------------------------
# update_paid — AP cash-side balance update (mirrors update_received)
# ---------------------------------------------------------------------------

def update_paid(
    header,
    new_paid: Decimal,
) -> Dict[str, Any]:
    """Update the paid amount and recompute balance on a Receipt header.

    AP mirror of update_received(). Called by cash_pending_receipt after
    a cash-out cash is applied or unapplied. This is the ONLY function
    that should modify totals.paid and totals.balance on a Receipt.

    Does NOT re-sum lines — only updates the cash side of the envelope.
    """
    new_paid = _d(new_paid)
    totals = getattr(header, 'totals', None) or {}
    total = _d(totals.get('total', 0))
    adjusted = _d(totals.get('adjusted', 0))
    new_balance = balance_of(total, new_paid, adjusted)

    from apps.transactions.services.cash.cash_pending import cash_state
    # A payable's paid state is this figure, as an invoice's is; paying it in full sets 'paid'
    # (settle_paid_status, Bill 2026-11-27). The system never writes open or partially-paid.
    was_state = _was_cash_state(totals, 'receipt')
    totals['paid'] = float(new_paid)
    totals['balance'] = float(new_balance)
    totals['cash_state'] = cash_state(total, new_paid + adjusted)
    header.totals = totals

    _save_cash_side(header, settle_paid_status(header, was_state, totals['cash_state']))

    logger.info(
        "Updated paid for %s #%s: paid=%.2f balance=%.2f",
        header._meta.model_name, header.pk, float(new_paid), float(new_balance),
    )

    return {
        'total': float(total),
        'paid': float(new_paid),
        'adjusted': float(adjusted),
        'balance': float(new_balance),
    }


# ---------------------------------------------------------------------------
# recalculate_line — single line recalc + parent totals update
# ---------------------------------------------------------------------------

def recalculate_line(
    line_id: int,
    model_name: str,
) -> Dict[str, Any]:
    """Save one line (its envelopes are normalized) and recompute its document's totals.

    A line's amounts are computed by compute_totals with its document, nowhere else.

    Returns the line-level result plus the parent totals result.
    """
    from apps.core.constants.model_registry import get_model_meta

    meta = get_model_meta(model_name)
    if not meta:
        raise ValueError(f"Unknown line model: {model_name}")

    LineModel = meta.import_model()
    try:
        line = LineModel.objects.get(pk=line_id)
    except LineModel.DoesNotExist:
        raise ValueError(f"{model_name} #{line_id} not found")

    # Save the line — ensure_json_defaults() normalizes its envelopes
    update_fields = ['cost']
    if hasattr(line, 'price'):
        update_fields.append('price')
    line.save(update_fields=update_fields)

    # Build result from the model's computed values
    qty_data = getattr(line, 'quantity', None) or {}
    qty = _d(qty_data.get('active', 0) or 0)
    line_result = {'line_id': line_id, 'quantity': float(qty)}


    # Now recalculate parent totals
    parent = getattr(line, 'parent', None)
    if parent is None:
        return {'line': line_result, 'totals': None, 'message': 'No parent transaction found'}

    parent_model_name = parent._meta.model_name
    parent_id = parent.pk
    totals_result = recalculate_totals(parent_id, parent_model_name)

    return {
        'line': line_result,
        'totals': totals_result,
    }
