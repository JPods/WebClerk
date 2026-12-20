"""
Journalize Service — Line-Level GL Posting
==========================================

Follows wc2 pattern: walk each line item, look up item.gls per line,
create proper Revenue/COGS/Inventory/AR entries per line, consolidate
by GL account per document.

Three journal types:
  - Sales Journal (invoices): AR debit, Revenue credit, COGS debit, Inventory credit
  - Receipt Journal (received receipts): Inventory debit / Received Not Billed credit per layer
    movement, and Received Not Billed debit / AP credit for the payable. A purchase posts nothing
    (Bill, 2026-09-28/30).
  - Cash Journal (cash_entries): Cash debit, AR credit

WebClerk is commerce, not accounting. We produce GL journal entries.
Accounting programs consume them.
"""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Optional
import logging
import time

from django.apps import apps as dj_apps
from django.db import models, transaction


logger = logging.getLogger(__name__)

IDA_MAX = 40   # common.models BaseModel.ida


def journal_ida(kind: str, source_ida) -> str:
    """The ida every journal line of one document shares: ``{kind}-{source ida}``.

    It names the document posted, not the account — the account has its own column, and
    appending it overflowed ida's 40 characters (defect B-2, 2026-09-23).

    Fails fast rather than truncating: a clipped ida would silently point at a different
    document, or at none.
    """
    ida = f'{kind}-{source_ida or ""}'
    if len(ida) > IDA_MAX:
        raise ValueError(
            f'Cannot journal {kind} {source_ida!r}: its journal reference {ida!r} is '
            f'{len(ida)} characters and the limit is {IDA_MAX}. Shorten the document\'s ida.')
    return ida


def _now_ms():
    return int(time.time() * 1000)


# ---------------------------------------------------------------------------
# GL Balance Check + ForceToBalance
# ---------------------------------------------------------------------------

# FX rounding absorption threshold (WC2 GL2 rule: < $2 auto-absorbed)
FX_ABSORPTION_LIMIT = Decimal('2.00')


def _fx_absorption_account() -> str:
    """FX rounding residue posts to the company's fx_gain_loss account."""
    from apps.accounts.services.chart import role_account
    return role_account('fx_gain_loss', used_by='FX rounding absorption')


def _check_balance(postings: dict, has_exchange_rate: bool = False) -> dict:
    """Verify journal postings balance to zero.

    Returns:
        {balanced: bool, residual: Decimal, absorbed: bool, absorption_account: str}

    If the document has a foreign exchange rate and the residual is under
    FX_ABSORPTION_LIMIT, we auto-absorb the difference into the FX rounding
    account (WC2 GL2 rule). Otherwise, the journal is flagged as out-of-balance.
    """
    total_debit = sum(p['debit'] for p in postings.values())
    total_credit = sum(p['credit'] for p in postings.values())
    residual = total_debit - total_credit

    if residual == 0:
        return {'balanced': True, 'residual': Decimal('0'), 'absorbed': False}

    # FX rounding absorption — only for foreign currency documents
    if has_exchange_rate and abs(residual) < FX_ABSORPTION_LIMIT:
        # Add an absorbing line to the postings dict
        side = 'credit' if residual > 0 else 'debit'
        fx_account = _fx_absorption_account()
        if fx_account not in postings:
            postings[fx_account] = {
                'debit': Decimal('0'), 'credit': Decimal('0'),
                'purpose': 'fx-rounding-absorption',
            }
        postings[fx_account][side] += abs(residual)
        return {
            'balanced': True,
            'residual': residual,
            'absorbed': True,
            'absorption_account': fx_account,
            'absorption_amount': float(abs(residual)),
        }

    return {'balanced': False, 'residual': residual, 'absorbed': False}


def force_to_balance(
    source_id: int,
    source_model: str,
    user_statement: str,
    forced_by: int = None,
    adjustment_account: str = '',
) -> dict:
    """Force an out-of-balance journal to balance by adding an adjusting line.

    Requires a user statement explaining why (e.g., "rounding error on very
    low cost item"). The statement is stored in three places:
      1. GlJournal.note on the adjusting line
      2. GlJournal.metadata on the adjusting line (full audit record)
      3. Source transaction metadata.gl_accounts.force_balance[]

    Args:
        source_id: PK of the source transaction
        source_model: 'invoice', 'cash', or 'purchase'
        user_statement: required explanation from user
        forced_by: contact_id of the user approving the force
        adjustment_account: GL account for the adjustment (defaults to the company fx_gain_loss account)

    Returns:
        {forced: bool, adjustment: {account, amount, side}, error: str}
    """
    if not user_statement or len(user_statement.strip()) < 10:
        return {'forced': False, 'error': 'User statement required (minimum 10 characters)'}

    GlJournal = dj_apps.get_model('accounts', 'GlJournal')
    adj_account = adjustment_account or _fx_absorption_account()

    # Get existing journal lines for this source
    existing = GlJournal.objects.filter(
        source_id=source_id, source_model=source_model,
    )
    if not existing.exists():
        return {'forced': False, 'error': 'No journal entries found for this source'}

    total_debit = sum(Decimal(str(e.debit or 0)) for e in existing)
    total_credit = sum(Decimal(str(e.credit or 0)) for e in existing)
    residual = total_debit - total_credit

    if residual == 0:
        return {'forced': False, 'error': 'Journal is already balanced'}

    side = 'credit' if residual > 0 else 'debit'
    amount = abs(residual)

    # Derive batch_id and ida from existing entries
    first = existing.first()
    batch_id = first.batch_id or ''
    ida = first.ida or journal_ida('FTB', f'{source_model}-{source_id}')

    audit_record = {
        'event': 'force_to_balance',
        'user_statement': user_statement.strip(),
        'forced_by': forced_by,
        'dt': _now_ms(),
        'residual': float(residual),
        'adjustment_account': adj_account,
        'adjustment_amount': float(amount),
        'adjustment_side': side,
    }

    with transaction.atomic():
        GlJournal.objects.create(
            ida=ida,
            account=adj_account,
            debit=float(amount) if side == 'debit' else None,
            credit=float(amount) if side == 'credit' else None,
            source='manual',
            type=first.type or 'general',
            source_id=source_id,
            source_model=source_model,
            batch_id=batch_id,
            note=f'Force-to-balance: {user_statement.strip()[:200]}',
            metadata=audit_record,
        )

        # Write audit trail to source transaction
        model_map = {
            'invoice': ('transactions', 'Invoice'),
            'cash': ('transactions', 'Cash'),
            'purchase': ('transactions', 'Purchase'),
            'receipt': ('transactions', 'Receipt'),
        }
        app_model = model_map.get(source_model)
        if app_model:
            try:
                Model = dj_apps.get_model(*app_model)
                instance = Model.objects.get(pk=source_id)
                meta = instance.metadata or {}
                gl_info = meta.setdefault('gl_accounts', {})
                force_log = gl_info.setdefault('force_balance', [])
                force_log.append(audit_record)
                Model.objects.filter(pk=source_id).update(
                    metadata=meta, dt_modified=_now_ms(),
                )
            except Exception:
                pass  # audit trail failure should not block the adjustment

    return {
        'forced': True,
        'adjustment': {'account': adj_account, 'amount': float(amount), 'side': side},
        'audit': audit_record,
    }


def _get_item_gls(item_id: int) -> dict:
    """Look up GL accounts for an item. Returns {revenue, cogs, inventory, purchase}."""
    try:
        Item = dj_apps.get_model('products', 'Item')
        item = Item.objects.get(pk=item_id)
        return item.gls or {}
    except Exception:
        return {}


def _jurisdiction_payable(jurisdiction_id) -> str:
    """The sales tax payable account of a tax jurisdiction, or '' when it names none."""
    if not jurisdiction_id:
        return ''
    TaxJurisdiction = dj_apps.get_model('accounts', 'TaxJurisdiction')
    return (TaxJurisdiction.objects.filter(pk=jurisdiction_id)
            .values_list('gl_account_payable', flat=True).first() or '')


def _item_ida(item_id) -> str:
    """The item's own reference, for a journal ida that names what was adjusted or built."""
    Item = dj_apps.get_model('products', 'Item')
    return Item.objects.filter(pk=item_id).values_list('ida', flat=True).first() or str(item_id)


def _get_org_gl_override(org_id: int, key: str) -> Optional[str]:
    """Check if org has a GL account override for a given key (ar, revenue, cash)."""
    try:
        OrgBase = dj_apps.get_model('orgs', 'OrgBase')
        org = OrgBase.objects.get(pk=org_id)
        gl_accounts = org.gl_accounts or {}
        return gl_accounts.get(key) if gl_accounts.get(key) else None
    except Exception:
        return None


def _category_entry(category: str) -> dict:
    """What the cash category list says of a category: its entry in the cash model definition Setting
    (selectlists.category), [{label, value}]. An entry may name its GL account, {.., gl_account}, and say it
    is no expense, {.., expense: false}. The older {gl_map: {category: account}} shape is read too. (A list
    here raised on .get, so any cash paid out with a category could not be journalized: found 2026-12-01.)"""
    if not category:
        return {}
    Setting = dj_apps.get_model('core', 'Setting')
    setting = Setting.objects.filter(purpose='wc:model', parent_model='cash').first()
    listed = (setting.config or {}).get('selectlists', {}).get('category') if setting else None
    if isinstance(listed, dict):
        return {'gl_account': (listed.get('gl_map') or {}).get(category)}
    return next((e for e in listed or [] if isinstance(e, dict) and e.get('value') == category), {})


def _get_category_gl(category: str) -> str:
    """GL account for an expense category bucket; one that names none posts to default_expense."""
    from apps.accounts.services.chart import role_account
    return (_category_entry(category).get('gl_account')
            or role_account('default_expense', used_by=f'expense category "{category or "(none)"}"'))


def _exchange_difference(cash) -> Optional[dict]:
    """What a payment is worth today beyond what its invoices booked, in base currency; None when
    nothing is owed to the exchange.

    Every stored amount is base currency. A payment P on an invoice written at rate R is P x R of
    the customer's money; at today's rate T that is worth P x R / T. The difference is
    P x R / T - P: a gain above zero, a loss below (Bill, 2026-12-18, Q311). P is what the payment
    paid on each invoice: its applications, or its own invoice when it has none yet. An adjustment
    (discount, write-off) is not money, so it has none.

    Raises ValueError when an invoice's currency has no rate today: without it the entry would
    leave the difference out and nobody would know.
    """
    from apps.accounts.services.exchange_rates import get_rate
    from apps.core.models.pending import Pending
    if cash.amount <= 0 or (cash.method or '').lower() in ADJUSTMENT_ROLES:
        return None
    paid: dict = {}
    for p in Pending.objects.filter(purpose='cash-application', changes__state='applied', changes__cash_id=cash.pk):
        if p.changes.get('invoice_id'):
            pk = int(p.changes['invoice_id'])
            paid[pk] = paid.get(pk, Decimal('0')) + Decimal(str(p.changes.get('amount') or 0))
    if not paid and cash.invoice_id:
        paid[cash.invoice_id] = Decimal(str(cash.amount)) - Decimal(str(cash.fee_amount or 0))
    invoices = dj_apps.get_model('transactions', 'Invoice').objects.in_bulk(list(paid))
    total, moved = Decimal('0'), []
    for pk, amount in paid.items():
        finance = (invoices[pk].finance or {}) if pk in invoices else {}
        written, currency = finance.get('exchange_rate'), finance.get('exchange_currency')
        if not written or not currency or Decimal(str(written)) == 1:
            continue                                    # home currency
        today = get_rate(currency)
        if not today:
            raise ValueError(f'Invoice {invoices[pk].ida} is in {currency} and there is no rate for {currency} '
                             f'today. Enter it in the exchange rates, then journalize cash {cash.ida}.')
        written = Decimal(str(written))
        if written == today:
            continue
        difference = (amount * written / today - amount).quantize(Decimal('0.01'), ROUND_HALF_UP)
        if difference:
            total += difference
            moved.append({'invoice_id': pk, 'currency': currency, 'captured_rate': float(written),
                          'current_rate': float(today), 'amount': float(difference)})
    if not total:
        return None
    return {'amount': float(total), 'direction': 'gain' if total > 0 else 'loss', 'invoices': moved}


# Default fallback accounts
def _role(role: str, used_by: str = '') -> str:
    """Account for a posting role from the company GL role map (chart-checked)."""
    from apps.accounts.services.chart import role_account
    return role_account(role, used_by=used_by)


# Adjustment cash settles AR without money; each posts to its own account.
ADJUSTMENT_ROLES = {
    'write-off': 'bad_debt_writeoff',
    'small-balance': 'small_balance_writeoff',
    'fx-gain': 'fx_gain_loss',
    'fx-loss': 'fx_gain_loss',
    'discount': 'discount_given',      # settlement discount, taken at payment time
}


def _paid_receipts(cash) -> dict:
    """{receipt: amount} of the payables a payment out settles: the receipt it names, else those its
    applications are on. Empty when it pays no payable."""
    from apps.core.models.pending import RECEIPT_CASH_PURPOSE, Pending
    Receipt = dj_apps.get_model('transactions', 'Receipt')
    if getattr(cash, 'receipt_id', None):
        named = Receipt.objects.filter(pk=cash.receipt_id).first()
        return {named: abs(Decimal(str(cash.amount or 0)))} if named else {}
    # What is still applied: an application taken off again pays nothing.
    applied: dict = {}
    for p in Pending.objects.filter(purpose=RECEIPT_CASH_PURPOSE, changes__cash_id=cash.pk,
                                    changes__state='applied').only('changes').order_by('pk'):
        key = (p.changes or {}).get('receipt_id')
        applied[key] = applied.get(key, Decimal('0')) + Decimal(str(p.changes.get('amount') or 0))
    receipts = Receipt.objects.in_bulk([key for key, amount in applied.items() if key and amount])
    return {receipts[key]: amount for key, amount in applied.items() if key in receipts}


def _paid_receipt(cash):
    """The receipt whose payable the whole of a payment out debits: the first it settles, when they all
    use one payable account or take all of it. None when it settles none, and when they differ and leave
    a remainder: the cash posts as it would unapplied, and each receipt's amount moves from there to its
    own account (cash_out_moves.move_for_applied)."""
    from apps.accounts.services.chart import role_account
    receipts = _paid_receipts(cash)
    roles = {_payable_role(receipt) for receipt in receipts}
    if (len(roles) > 1 and len({role_account(role, required=False) for role in roles}) > 1
            and sum(receipts.values()) < abs(Decimal(str(cash.amount or 0)))):
        return None
    return next(iter(receipts), None)


def _payable_role(receipt) -> str:
    return 'small_stings_payable' if getattr(receipt, 'source_type', None) == 'small-sting' else 'accounts_payable'


def _payable_account(receipt, used_by: str) -> tuple:
    """(account, purpose) a payable credits when it posts and its payment debits when it is
    paid: small_stings_payable for a Small-Sting, else accounts_payable."""
    role = _payable_role(receipt)
    return _role(role, used_by), role


def _posted_and_not_reversed(GlJournal, source_id: int, source_model: str) -> bool:
    """A record is journalized when it has more posted rows than reversal rows, so a
    reversed record can be corrected and posted again (Bite 2 #4)."""
    posted = GlJournal.objects.filter(source_id=source_id, source_model=source_model).count()
    reversed_ = GlJournal.objects.filter(source_id=source_id, source_model=f'{source_model}_reversal').count()
    return posted > reversed_


def _cash_posted_and_not_reversed(GlJournal, cash_id: int) -> bool:
    return _posted_and_not_reversed(GlJournal, cash_id, 'cash')


def _invoice_cost_of_goods(lines):
    """(movements, {item_id: cost}) for an invoice's lines: each unposted movement of theirs at its
    layer's fixed landed cost (issued out is cost, given back is negative cost), plus what each line
    still owes as an open deficit, at the deficit's unit cost."""
    InventoryMovement = dj_apps.get_model('products', 'InventoryMovement')
    Pending = dj_apps.get_model('core', 'Pending')
    line_ids = [l.pk for l in lines]
    movements = list(InventoryMovement.objects.select_related('inventory_layer').filter(
        parent_model='invoiceline', parent_id__in=line_ids, dt_journaled=0))
    cost: dict = {}
    for move in movements:
        unit = Decimal(str(((move.inventory_layer.cost if move.inventory_layer else {}) or {}).get('landed') or 0))
        cost[move.item_id] = cost.get(move.item_id, Decimal('0')) - Decimal(str(move.quantity)) * unit
    from apps.core.models.pending import DEFICIT_PURPOSE
    for deficit in Pending.objects.filter(purpose=DEFICIT_PURPOSE, dt_processed=0,
                                          changes__parent_model='invoiceline',
                                          changes__parent_id__in=line_ids):
        short = deficit.incremental_remaining('deficit_qty')
        unit = Decimal(str((deficit.changes or {}).get('unit_cost') or 0))
        item_id = int(deficit.record_id)
        cost[item_id] = cost.get(item_id, Decimal('0')) + Decimal(str(short)) * unit
    return movements, {k: v.quantize(Decimal('0.01')) for k, v in cost.items()}


def journalize_invoice(invoice_id: int) -> dict:
    """Journalize a single invoice — line-level GL posting.

    Header (from the totals envelope):
      - Debit AR for totals.total (customer's AR account or the company role)
      - Credit sales_tax_payable for totals.tax
      - Credit shipping_revenue for totals.shipping
      - Credit other_income for totals.other
    For each invoice line:
      - Credit Revenue for line totals.amount (item.gls.revenue, net of every discount)
      - Debit sales discounts for a settlement (cash) discount line
      - Debit COGS / Credit Inventory at the cost of the layers the lines consumed (their
        movements) plus what they took short (open deficits, at the average they opened at)
      - Debit COGS / Credit labor applied at the cost of our people's time
    Balanced when totals.total = sum of line extended + tax + shipping + other;
    anything else is reported as out of balance, never absorbed.

    Consolidates by GL account, then writes GlJournal records.
    Marks invoice metadata with gl_accounts.posted = true.

    Args:
        invoice_id: Invoice PK

    Returns:
        {created: int, postings: [{account, debit, credit, purpose}], error: str}
    """
    GlJournal = dj_apps.get_model('accounts', 'GlJournal')
    Invoice = dj_apps.get_model('transactions', 'Invoice')
    InvoiceLine = dj_apps.get_model('transactions', 'InvoiceLine')

    try:
        invoice = Invoice.objects.get(pk=invoice_id)
    except Invoice.DoesNotExist:
        return {'created': 0, 'error': f'Invoice {invoice_id} not found'}

    # Skip consignment invoices — revenue not yet earned (wc2 pattern).
    # Any invoice with status 'consigned' is skipped until status changes.
    inv_status = getattr(invoice, 'status', '') or ''
    if inv_status.lower() == 'consigned':
        return {'created': 0, 'status': 'skipped_consigned',
                'error': 'Consigned invoice — revenue deferred until status changes'}

    # Skip deferred invoices — revenue recognition delayed until dt_needed.
    # dt_needed serves as the "recognize after" date for deferred revenue.
    if inv_status.lower() == 'deferred':
        dt_needed = getattr(invoice, 'dt_needed', None) or 0
        if dt_needed > _now_ms():
            return {'created': 0, 'status': 'skipped_deferred',
                    'error': 'Deferred invoice — revenue not recognized until deferred date'}
        # Date has passed — allow journalization to proceed

    # Guard against double-posting (a reversed invoice may be corrected and posted again)
    if _posted_and_not_reversed(GlJournal, invoice_id, 'invoice'):
        return {'created': 0, 'error': 'Already journalized'}

    lines = InvoiceLine.objects.filter(invoice_id=invoice_id)
    if not lines.exists():
        return {'created': 0, 'error': 'No lines to journalize'}

    # Determine customer AR account
    customer_id = invoice.customer_id
    ar_account = _role('accounts_receivable')
    if customer_id:
        override = _get_org_gl_override(customer_id, 'ar')
        if override:
            ar_account = override

    # Accumulate postings by account
    postings = {}  # {account: {debit: Decimal, credit: Decimal, purpose: str}}

    def _add(account, side, amount, purpose):
        if account not in postings:
            postings[account] = {'debit': Decimal('0'), 'credit': Decimal('0'), 'purpose': purpose}
        postings[account][side] += amount

    for line in lines:
        # Lines the totals engine routes to a header total (tax, shipping,
        # finance charge) post through that total below, not as line revenue.
        line_type = getattr(line, 'line_type', 'product') or 'product'
        if line_type in ('tax', 'shipping', 'finance-charge'):
            continue
        extended = Decimal(str((line.totals or {}).get('amount', 0) or 0))
        if extended == 0:
            continue
        if line_type == 'discount':
            # A settlement (cash) discount: the customer paid less; debit sales discounts.
            _add(_role('discount_given', f'invoice {invoice.ida} discount'), 'debit', -extended, 'sales_discount')
            continue

        # Get item GL accounts
        item_id = line.item_fk_id
        if not item_id:
            item_data = line.item or {}
            item_id = item_data.get('item_id')

        item_gls = _get_item_gls(item_id) if item_id else {}

        # Revenue account — check customer override first, then item, then default
        rev_account = item_gls.get('revenue') or _role('sales_revenue')
        if customer_id:
            cust_rev = _get_org_gl_override(customer_id, 'revenue')
            if cust_rev:
                rev_account = cust_rev

        # Revenue credit (what we earned)
        _add(rev_account, 'credit', extended, 'sales_revenue')

    # COGS from the layers the invoice's lines consumed, at each layer's fixed cost, and from what
    # they took short (an open deficit, at the average it opened at). Never the item's cost:
    # inventory leaves the GL exactly as the layers say it did (Bill, 2026-09-28/30).
    movements, cost_by_item = _invoice_cost_of_goods(lines)
    for item_id, cost in cost_by_item.items():
        if not cost:
            continue
        item_gls = _get_item_gls(item_id) if item_id else {}
        _add(item_gls.get('cogs') or _role('cost_of_goods_sold'), 'debit', cost, 'cost_of_goods')
        _add(item_gls.get('inventory') or _role('inventory'), 'credit', cost, 'inventory')

    # Our people's time holds no layer: its cost is the line's own, against labor applied, which
    # payroll clears (Bill, 2026-12-17: "convert line data into revenues and costs"). Time billed
    # at no price (administrative) still posts its cost.
    from apps.transactions.services.time_billing import labor_cost
    for item_id, cost in labor_cost(lines).items():
        _add(_get_item_gls(item_id).get('cogs') or _role('cost_of_goods_sold'), 'debit', cost, 'cost_of_labor')
        _add(_role('labor_applied', f'invoice {invoice.ida} labor'), 'credit', cost, 'labor_applied')

    # Header amounts: what the customer owes, and the parts that are not line revenue.
    totals = invoice.totals if isinstance(getattr(invoice, 'totals', None), dict) else {}
    def _amt(key):
        return Decimal(str(totals.get(key, 0) or 0)).quantize(Decimal('0.01'))
    ar_total = _amt('total')
    if ar_total:
        _add(ar_account, 'debit', ar_total, 'accounts_receivable')
    # Tax posts to the jurisdiction's payable account when it names one. The account is
    # read from the jurisdiction the invoice names, never copied onto the invoice: one
    # source, and an account renamed in the chart reaches every invoice (wc3, 2026-10-25).
    finance = invoice.finance if isinstance(getattr(invoice, 'finance', None), dict) else {}
    tax_account = _jurisdiction_payable(finance.get('sales_tax_id'))
    if tax_account:
        from apps.accounts.services.chart import require_account
        require_account(tax_account, used_by=f'invoice {invoice.ida} tax jurisdiction '
                                             f'{finance.get("sales_tax_id")}')
    for key, role, purpose in (('tax', 'sales_tax_payable', 'sales_tax'),
                               ('shipping', 'shipping_revenue', 'shipping'),
                               ('finance_charge', 'finance_charge_income', 'finance_charge'),
                               ('other', 'other_income', 'other_charges')):
        amount = _amt(key)
        if amount:
            account = tax_account if key == 'tax' and tax_account else _role(role, f'invoice {invoice.ida} {key}')
            _add(account, 'credit', amount, purpose)

    if not postings:
        return {'created': 0, 'error': 'No amounts to post'}

    # A credit (a negative quantity: a return, a credit memo) arrives as a negative amount on its
    # usual side. It posts on the other side; the writer below writes only amounts above zero, so
    # left negative it posted nothing and the invoice locked all the same (found 2026-11-13).
    for data in postings.values():
        for side, other in (('debit', 'credit'), ('credit', 'debit')):
            if data[side] < 0:
                data[other] += -data[side]
                data[side] = Decimal('0')

    # Verify balance — with FX rounding absorption for foreign currency
    finance = invoice.finance or {}
    has_fx = bool(finance.get('exchange_rate') and finance.get('exchange_rate') != 1)
    balance_check = _check_balance(postings, has_exchange_rate=has_fx)
    if not balance_check['balanced']:
        return {
            'created': 0,
            'status': 'exception',
            'error': f'Out of balance: residual={balance_check["residual"]}',
            'source_id': invoice_id,
            'source_model': 'invoice',
            'postings': [],
        }

    try:
        ida = journal_ida('SJ', invoice.ida)
    except ValueError as e:
        return {'created': 0, 'status': 'exception', 'error': str(e),
                'source_id': invoice_id, 'source_model': 'invoice', 'postings': []}

    # Write GlJournal records
    created = 0
    posting_list = []
    with transaction.atomic():
        for account, data in postings.items():
            if data['debit'] > 0:
                GlJournal.objects.create(
                    ida=ida,
                    account=account,
                    debit=float(data['debit']),
                    credit=None,
                    source='automation',
                    type='sales',
                    source_id=invoice_id,
                    source_model='invoice',
                )
                created += 1
                posting_list.append({'account': account, 'debit': float(data['debit']), 'credit': 0, 'purpose': data['purpose']})
            if data['credit'] > 0:
                GlJournal.objects.create(
                    ida=ida,
                    account=account,
                    debit=None,
                    credit=float(data['credit']),
                    source='automation',
                    type='sales',
                    source_id=invoice_id,
                    source_model='invoice',
                )
                created += 1
                posting_list.append({'account': account, 'debit': 0, 'credit': float(data['credit']), 'purpose': data['purpose']})

        # Mark invoice as journalized — dt_journaled non-zero = locked
        now = _now_ms()
        Invoice.objects.filter(pk=invoice_id).update(
            dt_journaled=now,
            dt_modified=now,
        )
        dj_apps.get_model('products', 'InventoryMovement').objects.filter(
            pk__in=[m.pk for m in movements]).update(dt_journaled=now)

    # Accrue commission if present on this invoice
    commission_result = None
    invoice.refresh_from_db()
    comm = invoice.commission or {}
    if comm.get('reps') and not comm.get('accrued'):
        try:
            from apps.transactions.services.pricing.commission_compute import accrue_commission
            commission_result = accrue_commission(invoice_id, 'invoice')
            created += commission_result.get('created', 0)
            posting_list.extend(commission_result.get('entries', []))
        except Exception:
            pass  # commission accrual failure should not block invoice journalization

    result = {'created': created, 'postings': posting_list, 'invoice_ida': invoice.ida}
    if commission_result:
        result['commission_accrued'] = commission_result.get('total_accrued', 0)
    return result


def _is_expense_category(category: str) -> bool:
    """A person said which expense it is. The cash category list says which categories are none
    (expense: false, transactions 0070); one of the company's own is an expense."""
    return bool(category) and _category_entry(category).get('expense') is not False


def customer_of(cash):
    """The id of the customer a cash is for: its own, else its invoice's."""
    return cash.customer_id or (cash.invoice.customer_id if cash.invoice_id else None)


def cash_out_side(cash) -> str:
    """What cash paid out is in the books: 'payable' (it pays what we owe), 'receivable' (a customer's
    refund, which waits for its credit memo) or 'expense' (nobody's). Once posted the journal says it, and
    the ledger follows; before, what it will post as."""
    from apps.accounts.services.cash_out_moves import posted_to
    _, posted, left = posted_to(cash)
    if left > 0:
        return posted
    if cash.is_prepayment or _paid_receipt(cash) is not None:
        return 'payable'
    return 'receivable' if customer_of(cash) and not _is_expense_category(cash.category) else 'expense'


def settles_payable(cash) -> bool:
    """Cash paid out against what we owe: a prepayment, or a payment of one or more receipts."""
    return cash_out_side(cash) == 'payable'


def _receivable_account(customer_id) -> str:
    """The customer's own receivables account, else the company's: what their invoices post to."""
    return (customer_id and _get_org_gl_override(customer_id, 'ar')) or _role('accounts_receivable')


def cash_out_accounts(cash) -> tuple:
    """(debit account, its purpose, cash account) of cash paid out: the one answer for its journal
    entry and for its preview (metadata.gl_accounts).

    A payment of a payable settles the liability the payable credited: accounts_payable, or
    small_stings_payable for a Small-Sting (Bill, 2026-10-22 — it debited an expense, so every paid
    bill was expensed twice: once by the receipt's journal through AP, once here). A prepayment
    debits accounts_payable before there is a bill (Bill, 2026-12-20, Q417), so the receipt that uses
    it brings the cost and the payment does not.

    Cash paid to a customer is a refund: it debits receivables, applied or not, for the credit memo
    credits them (Bill, 2026-12-20: "I have always paid them as a credit memo (negative invoice) cleared
    by a negative cash"). Cash that is none of these, or that a person gave an expense category, is a
    direct expense: its category's account.

    A negative adjustment (a write-off of what a credit memo leaves) moves no money: its own account is
    credited, not cash."""
    Purchase = dj_apps.get_model('transactions', 'Purchase')
    side = 'payable' if cash.is_prepayment else cash_out_side(cash)
    payee_id = Purchase.objects.filter(pk=cash.purchase_id).values_list('vendor_id', flat=True).first()
    if cash.is_prepayment:
        debit = _role('accounts_payable', f'prepayment {cash.ida}'), 'accounts_payable'
    elif side == 'payable':
        debit = _payable_account(_paid_receipt(cash), f'cash {cash.ida}')
    elif side == 'receivable':
        payee_id = customer_of(cash)
        debit = _receivable_account(payee_id), 'accounts_receivable'
    else:
        debit = _get_category_gl(cash.category), 'expense'
    method = (cash.method or '').lower()
    if side == 'receivable' and method in ADJUSTMENT_ROLES:
        return (*debit, _role(ADJUSTMENT_ROLES[method], f'cash {cash.ida} {method}'))
    return (*debit, (payee_id and _get_org_gl_override(payee_id, 'cash')) or _role('undeposited_funds'))


def account_side(account: str, cash) -> str:
    """Which of cash_out_side's three an account posted to is."""
    from apps.accounts.services.chart import role_account
    if account in [role_account(role, required=False) for role in PAYABLE_ROLES]:
        return 'payable'
    GlAccount = dj_apps.get_model('accounts', 'GlAccount')
    if (account == _receivable_account(customer_of(cash))
            or GlAccount.objects.filter(ida=account, category='receivables').exists()):
        return 'receivable'
    return 'expense'


PAYABLE_ROLES = ('accounts_payable', 'small_stings_payable')


def expense_postings(cash_ids=None):
    """The standing journal rows (not reversed) by which cash paid out first debited an expense: any account
    but payables and receivables (cash_out_accounts). The journal is what was posted; marking the cash
    afterwards changes nothing there."""
    GlJournal = dj_apps.get_model('accounts', 'GlJournal')
    Cash = dj_apps.get_model('transactions', 'Cash')
    from apps.accounts.services.chart import role_account
    GlAccount = dj_apps.get_model('accounts', 'GlAccount')
    owed = [role_account(role, required=False) for role in (*PAYABLE_ROLES, 'accounts_receivable')]
    paid_out = Cash.objects.filter(amount__lt=0)
    if cash_ids is not None:
        paid_out = paid_out.filter(pk__in=cash_ids)
    reversals = GlJournal.objects.filter(source_model='cash_reversal', reversal_of__isnull=False)
    return (GlJournal.objects.filter(source_model='cash', event_id='', debit__gt=0, source_id__in=paid_out.values('pk'))
            .exclude(account__in=[a for a in owed if a])
            .exclude(account__in=GlAccount.objects.filter(category='receivables').values('ida'))
            .exclude(pk__in=reversals.values('reversal_of')))


def _record_exchange_loss(cash, fx: Optional[dict]) -> None:
    """The Erosion of an exchange loss; one per payment, replaced when it is posted again."""
    Erosion = dj_apps.get_model('accounts', 'Erosion')
    Erosion.objects.filter(category='fx-loss', source_model='cash', source_id=cash.pk, is_auto=True).delete()
    if not fx or fx['direction'] != 'loss':
        return
    from django.utils import timezone
    from apps.accounts.services.value_erosion import _process_comment
    Erosion.objects.create(
        category='fx-loss', amount=abs(Decimal(str(fx['amount']))), org_id=cash.customer_id,
        contact_id=cash.contact_id, source_model='cash', source_id=cash.pk, parent_model='invoice',
        parent_id=fx['invoices'][0]['invoice_id'], dt_event=timezone.now(), is_auto=True,
        comments=_process_comment(f'Exchange loss of {abs(fx["amount"])} on cash {cash.ida}'))


def journalize_cash(cash_id: int) -> dict:
    """Journalize a cash entry — checkbook convention (signed amounts).

    Positive amount (received): Cash debit, AR credit — money in.
    Negative amount (disbursed): Cash credit, and the debit cash_out_accounts names — money out.

    Args:
        cash_id: Cash PK

    Returns:
        {created: int, postings: [...], error: str}
    """
    GlJournal = dj_apps.get_model('accounts', 'GlJournal')
    Cash = dj_apps.get_model('transactions', 'Cash')

    try:
        cash = Cash.objects.get(pk=cash_id)
    except Cash.DoesNotExist:
        return {'created': 0, 'error': f'Cash {cash_id} not found'}

    if _cash_posted_and_not_reversed(GlJournal, cash_id):
        return {'created': 0, 'error': 'Already journalized'}

    # H11: Cash on Hold skip GL (WC2 GL_JrnlCash rule)
    pay_status = (getattr(cash, 'status', '') or '').lower()
    if pay_status == 'on-hold':
        return {'created': 0, 'status': 'skipped_hold', 'error': f'Cash on hold (status={cash.status})'}

    # A card payment in flight (connection-payservice) holds its amount in metadata.payservice
    # until the gateway says yes: it is not a zero-amount cash, it is not yet anything (Fable).
    if getattr(cash, 'purpose', '') == 'connection-payservice':
        return {'created': 0, 'status': 'skipped_payservice', 'cash_ida': cash.ida}

    # H10: Zero-amount cash auto-complete without GL (WC2 GL_JrnlCash rule)
    # Adjusting entries, memo credits — mark as journalized immediately.
    amount = Decimal(str(getattr(cash, 'amount', 0) or 0))
    if amount == 0:
        now = _now_ms()
        from django.utils import timezone
        Cash.objects.filter(pk=cash_id).update(
            dt_journaled=now, dt_processed=timezone.now(), dt_modified=now,
        )
        return {'created': 0, 'status': 'auto_completed', 'cash_ida': cash.ida,
                'message': 'Zero-amount cash auto-completed without GL entry'}

    abs_amount = abs(amount)
    is_received = amount > 0  # positive = money in, negative = money out

    # Determine accounts — check org overrides
    cash_account = _role('undeposited_funds')

    if is_received:
        # AR receipt: Cash debit, AR credit
        offset_account = _role('accounts_receivable')
        invoice_id = getattr(cash, 'invoice_id', None)
        if invoice_id:
            try:
                Invoice = dj_apps.get_model('transactions', 'Invoice')
                inv = Invoice.objects.get(pk=invoice_id)
                if inv.customer_id:
                    cash_override = _get_org_gl_override(inv.customer_id, 'cash')
                    ar_override = _get_org_gl_override(inv.customer_id, 'ar')
                    if cash_override:
                        cash_account = cash_override
                    if ar_override:
                        offset_account = ar_override
            except Exception:
                pass
        debit_account, debit_purpose = cash_account, 'cash_receipt'
        credit_account, credit_purpose = offset_account, 'accounts_receivable'
        # An adjustment settles AR without money: it debits its own account, never cash (Bite 2 #2).
        method = (getattr(cash, 'method', '') or '').lower()
        if method in ADJUSTMENT_ROLES:
            debit_account = _role(ADJUSTMENT_ROLES[method], f'cash {cash.ida} {method}')
            debit_purpose = method
    else:
        try:
            debit_account, debit_purpose, cash_account = cash_out_accounts(cash)
        except ValueError as e:
            return {'created': 0, 'status': 'exception', 'error': str(e),
                    'source_id': cash_id, 'source_model': 'cash', 'postings': []}
        credit_account, credit_purpose = cash_account, 'cash_disbursement'

    try:
        ida = journal_ida('CJ', cash.ida)
    except ValueError as e:
        return {'created': 0, 'status': 'exception', 'error': str(e),
                'source_id': cash_id, 'source_model': 'cash', 'postings': []}

    try:
        fx = _exchange_difference(cash)
    except ValueError as e:
        return {'created': 0, 'status': 'exception', 'error': str(e),
                'source_id': cash_id, 'source_model': 'cash', 'postings': []}

    created = 0
    posting_list = []
    with transaction.atomic():

        GlJournal.objects.create(
            ida=ida,
            account=debit_account,
            debit=float(abs_amount),
            credit=None,
            source='automation',
            type='general',
            source_id=cash_id,
            source_model='cash',
        )
        created += 1
        posting_list.append({'account': debit_account, 'debit': float(abs_amount), 'credit': 0, 'purpose': debit_purpose})

        GlJournal.objects.create(
            ida=ida,
            account=credit_account,
            debit=None,
            credit=float(abs_amount),
            source='automation',
            type='general',
            source_id=cash_id,
            source_model='cash',
        )
        created += 1
        posting_list.append({'account': credit_account, 'debit': 0, 'credit': float(abs_amount), 'purpose': credit_purpose})

        # Dual pricing surcharge — post card surcharge to surcharge revenue GL
        fee_amount = Decimal(str(getattr(cash, 'fee_amount', 0) or 0))
        if is_received and fee_amount > 0:
            meta = cash.metadata if isinstance(getattr(cash, 'metadata', None), dict) else {}
            fees = meta.get('processing_fees', [])
            is_dual_pricing = any(f.get('type') == 'dual-pricing-surcharge' for f in fees)
            if is_dual_pricing:
                from apps.transactions.services.pricing.dual_pricing import get_dual_pricing_config
                dp_config = get_dual_pricing_config()
                surcharge_gl = dp_config.get('gl_account') or _role('other_income', 'dual pricing surcharge')
                GlJournal.objects.create(
                    ida=ida,
                    account=surcharge_gl,
                    debit=None,
                    credit=float(fee_amount),
                    source='automation',
                    type='general',
                    source_id=cash_id,
                    source_model='cash',
                )
                created += 1
                posting_list.append({
                    'account': surcharge_gl, 'debit': 0,
                    'credit': float(fee_amount), 'purpose': 'dual-pricing-surcharge',
                })
                # The debit side of the surcharge is already captured in the
                # full cash_receipt debit (abs_amount includes surcharge).
                # This credit splits the surcharge revenue from AR.

        # The exchange difference, in this entry: cash on one side, the exchange difference
        # account on the other (Bill, 2026-12-18, Q311). A gain debits cash, a loss credits it.
        if fx:
            difference = abs(fx['amount'])
            fx_account = _role('fx_gain_loss', f'cash {cash.ida} exchange {fx["direction"]}')
            debit, credit = ((cash_account, fx_account) if fx['direction'] == 'gain' else (fx_account, cash_account))
            note = f'Exchange {fx["direction"]}: ' + ', '.join(
                f'{i["currency"]} {i["captured_rate"]} to {i["current_rate"]}' for i in fx['invoices'])
            for account, side in ((debit, 'debit'), (credit, 'credit')):
                GlJournal.objects.create(
                    ida=ida, account=account, source='automation', type='general', note=note,
                    source_id=cash_id, source_model='cash', **{'debit': None, 'credit': None, side: difference})
                created += 1
                posting_list.append({'account': account, 'debit': 0, 'credit': 0, side: difference,
                                     'purpose': f'fx-{fx["direction"]}'})
        before = cash.metadata or {}
        if fx or 'fx' in before:                        # posted again, it says this posting's
            kept = {k: v for k, v in before.items() if k != 'fx'}
            Cash.objects.filter(pk=cash_id).update(metadata={**kept, **({'fx': fx} if fx else {})})
        _record_exchange_loss(cash, fx)

        if not is_received:                             # applied already, to what this entry did not debit
            from apps.accounts.services.cash_out_moves import move_for_applied
            for row in move_for_applied(cash):
                created += 1
                posting_list.append({'account': row.account, 'debit': row.debit or 0, 'credit': row.credit or 0,
                                     'purpose': f'applied ({row.note})'})

        # Mark cash as journalized — dt_journaled non-zero = locked
        now = _now_ms()
        from django.utils import timezone
        Cash.objects.filter(pk=cash_id).update(
            dt_journaled=now,
            dt_processed=timezone.now(),
            dt_modified=now,
        )

    result = {'created': created, 'postings': posting_list, 'cash_ida': cash.ida}
    if fx:
        result['fx'] = fx
    return result


def journalize_receipt(receipt_id: int, post_unallocated: bool = False) -> dict:
    """Journalize a received receipt: payables from the receipt, inventory from its layers
    (Bill, 2026-09-28/30; plan 2026-09-30-gl-by-layer.md). The PO posts nothing.

    - Each received movement of this receipt's lines that is not yet journalized: Dr inventory /
      Cr received_not_billed at quantity x its layer's landed cost as it stands when posted (a
      received line's cost may be corrected until then; Bill, 2026-11-25). One pair per movement,
      addressed by its id (GlJournal.event_id), so it can be reversed on its own.
    - The payable: Dr received_not_billed / Cr accounts_payable at what the vendor bills, the sum
      of the received lines' amounts.
    - What is left in received_not_billed is landed cost someone else bills (freight, duty): the
      accrual until that bill is entered, listed by the checker.

    - A charge no line carries (totals.unallocated): Dr the unallocated_receipt role's account
      / Cr received_not_billed, so nothing is left dangling in the receipt (Bill, 2026-11-25).
      One expense account for every kind of charge (Bill, 2026-11-26); the row's event_id and
      note name the kind and the receipt. Only with ``post_unallocated``: without it a receipt
      with unallocated charges answers error 'Unallocated charges' and names them, and the
      person confirms. readmes/113-unallocated-charges-at-journalize.md

    Sets dt_journaled on the receipt and on each movement it posted. Refuses a receipt that is
    journalized already or has received nothing.
    """
    GlJournal = dj_apps.get_model('accounts', 'GlJournal')
    Receipt = dj_apps.get_model('transactions', 'Receipt')
    ReceiptLine = dj_apps.get_model('transactions', 'ReceiptLine')
    InventoryMovement = dj_apps.get_model('products', 'InventoryMovement')

    receipt = Receipt.objects.filter(pk=receipt_id).first()
    if receipt is None:
        return {'created': 0, 'error': f'Receipt {receipt_id} not found'}
    if receipt.dt_journaled:
        return {'created': 0, 'error': 'Already journalized'}

    lines = list(ReceiptLine.objects.filter(receipt_id=receipt_id))
    received = [l for l in lines if float((l.quantity or {}).get('active') or 0) > 0]
    if not received:
        return {'created': 0, 'error': 'Nothing received: receive the receipt first'}
    from apps.transactions.services.pricing.totals_compute import receipt_unallocated
    unallocated = {comp: amount for comp, amount in receipt_unallocated(receipt, lines).items() if amount}
    if unallocated and not post_unallocated:
        return {'created': 0, 'error': 'Unallocated charges',
                'unallocated': {comp: float(amount) for comp, amount in unallocated.items()}}
    movements = list(InventoryMovement.objects.select_related('inventory_layer').filter(
        parent_model='receiptline', parent_id__in=[l.pk for l in lines],
        movement_type=InventoryMovement.MOVEMENT_RECEIPT, dt_journaled=0))

    rows = []    # (account, debit, credit, type, event_id[, note])
    rnb = _role('received_not_billed', used_by=f'receipt {receipt.ida}')
    for comp, amount in unallocated.items():
        # Owed, and carried by no line: it posts to the unallocated-receipt account, noted. More
        # than the charge was put on the lines when the amount is negative; the entry turns round.
        account = _role('unallocated_receipt', used_by=f'receipt {receipt.ida} unallocated {comp}')
        note = f'unallocated {comp}: on receipt {receipt.ida}, carried by no line'
        debit, credit = (account, rnb) if amount > 0 else (rnb, account)
        rows.append((debit, abs(amount), Decimal('0'), 'general', f'unallocated:{comp}', note))
        rows.append((credit, Decimal('0'), abs(amount), 'general', f'unallocated:{comp}', note))
    for move in movements:
        layer = move.inventory_layer
        unit = Decimal(str((layer.cost or {}).get('landed') or 0))
        value = (Decimal(str(move.quantity)) * unit).quantize(Decimal('0.01'))
        if not value:
            continue
        item_gls = _get_item_gls(move.item_id) if move.item_id else {}
        inv_account = item_gls.get('inventory') or _role('inventory')
        # A received quantity corrected down before journalizing is a negative movement: it nets
        # as Cr inventory / Dr received_not_billed (readme 108, "Amendment confirmed").
        debit, credit = (inv_account, rnb) if value > 0 else (rnb, inv_account)
        rows.append((debit, abs(value), Decimal('0'), 'inventory', str(move.pk)))
        rows.append((credit, Decimal('0'), abs(value), 'inventory', str(move.pk)))

    # Shortages this receipt filled (inventory_layers.fill_deficits): those units were shipped or
    # used before they were received. Their cost is the layer's; if the document that took them
    # short already posted them at the deficit's cost, post only the difference (Bill, 2026-11-02).
    fills = list(InventoryMovement.objects.select_related('inventory_layer').filter(
        parent_model='receiptline', parent_id__in=[l.pk for l in lines],
        movement_type=InventoryMovement.MOVEMENT_ISSUE, metadata__has_key='deficit_fill', dt_journaled=0))
    for move in fills:
        fill = move.metadata['deficit_fill']
        qty = Decimal(str(fill['qty']))
        landed = Decimal(str(((move.inventory_layer.cost if move.inventory_layer else {}) or {}).get('landed') or 0))
        unit = landed - Decimal(str(fill['unit_cost'])) if fill.get('short_posted') else landed
        value = (qty * unit).quantize(Decimal('0.01'))
        if not value:
            continue
        item_gls = _get_item_gls(move.item_id) if move.item_id else {}
        used_by = f'receipt {receipt.ida} filling shortage #{fill["deficit_id"]}'
        target = {'cogs': item_gls.get('cogs') or _role('cost_of_goods_sold', used_by),
                  'wip': _role('work_in_process', used_by), 'scrap': _role('scrap', used_by)}[fill['target']]
        inv_account = item_gls.get('inventory') or _role('inventory', used_by)
        debit, credit = (target, inv_account) if value > 0 else (inv_account, target)
        rows.append((debit, abs(value), Decimal('0'), 'general', str(move.pk)))
        rows.append((credit, Decimal('0'), abs(value), 'general', str(move.pk)))
    movements += fills

    payable = sum((Decimal(str((l.totals or {}).get('amount', 0) or 0)) for l in received), Decimal('0'))
    payable = payable.quantize(Decimal('0.01'))
    if payable and receipt.source_type == 'small-sting':
        # A Small-Sting received nothing: it is a fine we owe the person who filed it (Bill,
        # 2026-10-22). A P&L event — Dr small_sting_expense / Cr small_stings_payable.
        used_by = f'small-sting receipt {receipt.ida}'
        rows.append((_role('small_sting_expense', used_by), payable, Decimal('0'), 'general', ''))
        rows.append((_payable_account(receipt, used_by)[0], Decimal('0'), payable, 'general', ''))
    elif payable:
        ap_account = _payable_account(receipt, f'receipt {receipt.ida}')[0]
        rows.append((rnb, payable, Decimal('0'), 'purchase', ''))
        rows.append((ap_account, Decimal('0'), payable, 'purchase', ''))

    debits = sum(r[1] for r in rows)
    credits = sum(r[2] for r in rows)
    inventory_net = (sum(r[1] for r in rows if r[0] != rnb and r[3] == 'inventory')
                     - sum(r[2] for r in rows if r[0] != rnb and r[3] == 'inventory'))
    if debits != credits:
        return {'created': 0, 'status': 'exception', 'source_id': receipt_id, 'source_model': 'receipt',
                'error': f'Out of balance: debits {debits} credits {credits}'}

    try:
        ida = journal_ida('RJ', receipt.ida)
    except ValueError as e:
        return {'created': 0, 'status': 'exception', 'error': str(e),
                'source_id': receipt_id, 'source_model': 'receipt', 'postings': []}

    now = _now_ms()
    with transaction.atomic():
        for account, debit, credit, kind, event_id, *rest in rows:
            GlJournal.objects.create(
                ida=ida, account=account,
                debit=float(debit) if debit else None, credit=float(credit) if credit else None,
                source='automation', type=kind, source_id=receipt_id, source_model='receipt',
                event_id=event_id, note=rest[0] if rest else '')
        InventoryMovement.objects.filter(pk__in=[m.pk for m in movements]).update(dt_journaled=now)
        Receipt.objects.filter(pk=receipt_id).update(dt_journaled=now, dt_modified=now)

    unallocated_total = sum(unallocated.values(), Decimal('0'))
    return {'created': len(rows), 'receipt_ida': receipt.ida,
            'inventory': float(inventory_net),
            'payable': float(payable),
            'unallocated': {comp: float(amount) for comp, amount in unallocated.items()},
            'received_not_billed': float(inventory_net + unallocated_total - payable)}


def _standing_event_ids(GlJournal, source_id: int, source_model: str) -> set:
    """Event ids with a posted GL row that no reversal names."""
    rows = GlJournal.objects.filter(source_id=source_id, source_model=source_model).exclude(event_id='')
    reversed_ids = set(GlJournal.objects.filter(reversal_of__in=rows.values('id'))
                       .values_list('reversal_of', flat=True))
    return {event_id for pk, event_id in rows.values_list('id', 'event_id') if pk not in reversed_ids}


#: What a poster answers when the record is accounted for with nothing of value to post: a zero
#: cash (auto_completed, the WC2 rule), a workorder whose work carried no value. The Journalize
#: report shows such a row ready, noted "completes with no GL entry".
COMPLETES_NO_ENTRIES = 'completes_no_entries'
COMPLETES_STATUSES = ('auto_completed', COMPLETES_NO_ENTRIES)


def _workorder_has_activity(wo, lines) -> bool:
    """Something was done on the workorder: a movement it ever caused, or an event on a line."""
    from django.db.models import Q
    InventoryMovement = dj_apps.get_model('products', 'InventoryMovement')
    if InventoryMovement.objects.filter(Q(parent_model='workorderline', parent_id__in=list(lines)) |
                                        Q(parent_model='workorder', parent_id=wo.pk)).exists():
        return True
    return any(line.events for line in lines.values())


def journalize_workorder(workorder_id: int) -> dict:
    """Post a workorder's unposted events (Bill, 2026-09-28: workorders journalize on command, per
    event; 2026-09-30: scrap is expensed; an opening is a count with config.opening).

    Production: a part consumed is Dr WIP / Cr inventory; the build is Dr inventory / Cr WIP (its
    layer's fixed cost); scrap is Dr scrap / Cr inventory; a part not tracked (labor, a service) is
    Dr WIP / Cr labor applied at the cost its event carries; a part taken short (an open deficit) is
    Dr WIP (or scrap) / Cr inventory at the deficit's cost. Once the workorder is complete, what WIP
    still holds for it is a variance (Dr/Cr inventory cost variance).
    Count: stock found is Dr inventory / Cr shrinkage, stock missing the reverse; an opening count
    credits opening-balance equity instead.

    Each pair carries its event's id (the movement, the line event, the deficit), so an event is
    posted once and can be reversed on its own. Movements it posts get dt_journaled.
    """
    GlJournal = dj_apps.get_model('accounts', 'GlJournal')
    WorkOrder = dj_apps.get_model('transactions', 'WorkOrder')
    WorkOrderLine = dj_apps.get_model('transactions', 'WorkOrderLine')
    InventoryMovement = dj_apps.get_model('products', 'InventoryMovement')
    Pending = dj_apps.get_model('core', 'Pending')
    from apps.core.models.pending import DEFICIT_PURPOSE

    wo = WorkOrder.objects.filter(pk=workorder_id).first()
    if wo is None:
        return {'created': 0, 'error': f'Workorder {workorder_id} not found'}
    lines = {l.pk: l for l in WorkOrderLine.objects.filter(workorder_id=wo.pk)}
    is_count = getattr(wo, 'kind', '') == 'count'
    opening = is_count and bool((wo.config or {}).get('opening'))
    used_by = f'workorder {wo.ida or wo.pk}'
    wip = _role('work_in_process', used_by)
    scrap = _role('scrap', used_by)
    count_other = _role('opening_balance_equity', used_by) if opening else scrap

    def _inventory(item_id):
        gls = _get_item_gls(item_id) if item_id else {}
        return gls.get('inventory') or _role('inventory', used_by)

    rows = []    # (account, debit, credit, event_id)

    def _pair(debit_account, credit_account, value, event_id):
        value = Decimal(str(value)).quantize(Decimal('0.01'))
        if value < 0:
            debit_account, credit_account, value = credit_account, debit_account, -value
        if value:
            rows.append((debit_account, value, Decimal('0'), event_id))
            rows.append((credit_account, Decimal('0'), value, event_id))

    # A movement names the line that caused it; an opening's layers name the workorder itself.
    from django.db.models import Q
    movements = list(InventoryMovement.objects.select_related('inventory_layer').filter(
        Q(parent_model='workorderline', parent_id__in=list(lines)) |
        Q(parent_model='workorder', parent_id=wo.pk), dt_journaled=0))
    for move in movements:
        line = lines.get(move.parent_id) if move.parent_model == 'workorderline' else None
        unit = Decimal(str(((move.inventory_layer.cost if move.inventory_layer else {}) or {}).get('landed') or 0))
        value = Decimal(str(move.quantity)) * unit          # + into stock, - out of stock
        inv = _inventory(move.item_id)
        other = count_other if is_count else (scrap if line is not None and line.line_type == 'scrap' else wip)
        _pair(inv, other, value, str(move.pk))

    posted = _standing_event_ids(GlJournal, wo.pk, 'workorder')
    labor = None
    for line in lines.values():
        for event in (line.events or []):
            if not isinstance(event, dict) or event.get('consumed') or 'cost' not in event:
                continue
            if event.get('id') in posted or line.line_type not in ('consume', 'scrap'):
                continue
            labor = labor or _role('labor_applied', used_by)
            _pair(scrap if line.line_type == 'scrap' else wip, labor, abs(Decimal(str(event['cost']))), event['id'])
    for deficit in Pending.objects.filter(purpose=DEFICIT_PURPOSE, dt_processed=0,
                                          changes__parent_model='workorderline',
                                          changes__parent_id__in=list(lines)):
        event_id = f'deficit-{deficit.pk}'
        if event_id in posted:
            continue
        line = lines.get((deficit.changes or {}).get('parent_id'))
        short = Decimal(str(deficit.incremental_remaining('deficit_qty')))
        unit = Decimal(str((deficit.changes or {}).get('unit_cost') or 0))
        target = scrap if line is not None and line.line_type == 'scrap' else wip
        _pair(target, _inventory(int(deficit.record_id)), short * unit, event_id)

    if not is_count and (wo.status or '') == 'complete':
        # What WIP still holds for this workorder once it is complete: rounding in the build's
        # unit cost, or a part costed differently from what the build carried.
        held = sum(((r.debit or 0) - (r.credit or 0)) for r in GlJournal.objects.filter(
            source_id=wo.pk, source_model__in=('workorder', 'workorder_reversal'), account=wip))
        held = Decimal(str(held)) + sum((d - c for a, d, c, _ in rows if a == wip), Decimal('0'))
        if held.quantize(Decimal('0.01')) and 'wip-variance' not in posted:
            _pair(_role('inventory_cost_variance', used_by), wip, held, 'wip-variance')

    if not rows:
        if movements:
            # Movements of no value (a layer costed 0) post nothing, but they are accounted for.
            InventoryMovement.objects.filter(pk__in=[m.pk for m in movements]).update(dt_journaled=_now_ms())
        # Work happened and nothing of value is left to post: it completes with no GL entry, as a
        # zero cash does, and the header is stamped. It used to answer "Nothing to journalize" and
        # leave the header open for good (wc_demo workorders 33, 43-47; FAULT 2026-11-27). A
        # workorder with nothing done yet still waits, and so does one already journalized or one
        # whose work has posted before: only work that never carried a value completes this way.
        if (not wo.dt_journaled and not posted
                and (movements or _workorder_has_activity(wo, lines))):
            now = _now_ms()
            WorkOrder.objects.filter(pk=wo.pk).update(dt_journaled=now, dt_modified=now)
            return {'created': 0, 'status': COMPLETES_NO_ENTRIES, 'workorder_ida': wo.ida}
        return {'created': 0, 'error': 'Nothing to journalize'}
    debits = sum(r[1] for r in rows)
    credits = sum(r[2] for r in rows)
    if debits != credits:
        return {'created': 0, 'status': 'exception', 'source_id': wo.pk, 'source_model': 'workorder',
                'error': f'Out of balance: debits {debits} credits {credits}'}
    try:
        ida = journal_ida('WJ', wo.ida or wo.pk)
    except ValueError as e:
        return {'created': 0, 'status': 'exception', 'error': str(e),
                'source_id': wo.pk, 'source_model': 'workorder', 'postings': []}
    now = _now_ms()
    with transaction.atomic():
        for account, debit, credit, event_id in rows:
            GlJournal.objects.create(
                ida=ida, account=account,
                debit=float(debit) if debit else None, credit=float(credit) if credit else None,
                source='automation', type='inventory', source_id=wo.pk, source_model='workorder',
                event_id=event_id)
        InventoryMovement.objects.filter(pk__in=[m.pk for m in movements]).update(dt_journaled=now)
        # The workorder is journalized: its lines are locked like any journalized document's, and
        # unjournalize reverses it. A further count goes on a new count workorder.
        WorkOrder.objects.filter(pk=wo.pk).update(dt_journaled=now, dt_modified=now)
    return {'created': len(rows), 'workorder_ida': wo.ida, 'events': len({r[3] for r in rows})}


# ---------------------------------------------------------------------------
# BOM Journal — inventory transfer on assembly build
# ---------------------------------------------------------------------------

def journalize_adjustment(item_id: int, qty: Decimal, cost: Decimal, reason: str = '') -> dict:
    """Journal entry for an inventory adjustment (scrap, draw, count variance).

    Debit/credit inventory + offset to adjustment expense account.
    Positive qty = found extra (debit inventory, credit adjustment).
    Negative qty = lost/scrapped (credit inventory, debit adjustment).
    """
    GlJournal = dj_apps.get_model('accounts', 'GlJournal')

    item_gls = _get_item_gls(item_id)
    inv_account = item_gls.get('inventory') or _role('inventory')
    adj_account = item_gls.get('cogs') or _role('cost_of_goods_sold')  # adjustments hit COGS by default

    amount = abs(qty * cost)
    if amount == 0:
        return {'created': 0, 'error': 'Zero amount'}

    created = 0
    posting_list = []
    batch_id = f'ADJ-{item_id}-{int(time.time())}'
    try:
        ida = journal_ida('ADJ', _item_ida(item_id))
    except ValueError as e:
        return {'created': 0, 'status': 'exception', 'error': str(e)}

    with transaction.atomic():
        if qty > 0:
            # Found extra inventory
            GlJournal.objects.create(
                ida=ida, account=inv_account,
                debit=float(amount), credit=None, source='automation', type='adjustment',
                source_id=item_id, source_model='adjustment', batch_id=batch_id,
                note=reason,
            )
            GlJournal.objects.create(
                ida=ida, account=adj_account,
                debit=None, credit=float(amount), source='automation', type='adjustment',
                source_id=item_id, source_model='adjustment', batch_id=batch_id,
                note=reason,
            )
        else:
            # Lost/scrapped inventory
            GlJournal.objects.create(
                ida=ida, account=adj_account,
                debit=float(amount), credit=None, source='automation', type='adjustment',
                source_id=item_id, source_model='adjustment', batch_id=batch_id,
                note=reason,
            )
            GlJournal.objects.create(
                ida=ida, account=inv_account,
                debit=None, credit=float(amount), source='automation', type='adjustment',
                source_id=item_id, source_model='adjustment', batch_id=batch_id,
                note=reason,
            )
        created = 2
        posting_list = [
            {'account': inv_account, 'amount': float(amount), 'side': 'debit' if qty > 0 else 'credit'},
            {'account': adj_account, 'amount': float(amount), 'side': 'credit' if qty > 0 else 'debit'},
        ]

    return {'created': created, 'postings': posting_list, 'batch_id': batch_id}


# ---------------------------------------------------------------------------
# Account summary — $ by account code by period (for Accounting tab)
# ---------------------------------------------------------------------------

def account_summary_by_period(year: int, month: int) -> list[dict]:
    """Summarize GL journal entries by account for a given month.

    Returns the data users retype into their accounting program:
    [{account, account_name, debit, credit, net}] sorted by account.
    """
    from django.db.models import Sum, Q
    from datetime import date

    GlJournal = dj_apps.get_model('accounts', 'GlJournal')
    GlAccount = dj_apps.get_model('accounts', 'GlAccount')

    period_start = date(year, month, 1)
    if month == 12:
        period_end = date(year + 1, 1, 1)
    else:
        period_end = date(year, month + 1, 1)

    # Convert to epoch ms for dt_created filter
    import calendar
    start_ms = int(calendar.timegm(period_start.timetuple()) * 1000)
    end_ms = int(calendar.timegm(period_end.timetuple()) * 1000)

    entries = (
        GlJournal.objects
        .filter(dt_created__gte=start_ms, dt_created__lt=end_ms)
        .values('account')
        .annotate(
            total_debit=Sum('debit'),
            total_credit=Sum('credit'),
        )
        .order_by('account')
    )

    # Build account name lookup
    account_names = dict(
        GlAccount.objects.filter(is_active=True)
        .values_list('ida', 'name')
    )

    result = []
    total_debit = Decimal('0')
    total_credit = Decimal('0')
    for row in entries:
        d = Decimal(str(row['total_debit'] or 0))
        c = Decimal(str(row['total_credit'] or 0))
        total_debit += d
        total_credit += c
        result.append({
            'account': row['account'],
            'account_name': account_names.get(row['account'], ''),
            'debit': float(d),
            'credit': float(c),
            'net': float(d - c),
        })

    return result


# ---------------------------------------------------------------------------
# Export formatter — one function, all formats
# ---------------------------------------------------------------------------

def export_journals(
    year: int,
    month: int,
    format: str = 'csv',
    division: str = '',
) -> str:
    """Export GL journal entries for a period in the specified format.

    Formats: 'csv', 'json', 'quickbooks_iif', 'tab'
    This is what the user downloads or sends to their bookkeeper.
    Most users just read the account_summary_by_period screen and retype.
    """
    import json as json_lib
    from datetime import date

    GlJournal = dj_apps.get_model('accounts', 'GlJournal')

    period_start = date(year, month, 1)
    if month == 12:
        period_end = date(year + 1, 1, 1)
    else:
        period_end = date(year, month + 1, 1)

    import calendar
    start_ms = int(calendar.timegm(period_start.timetuple()) * 1000)
    end_ms = int(calendar.timegm(period_end.timetuple()) * 1000)

    qs = GlJournal.objects.filter(dt_created__gte=start_ms, dt_created__lt=end_ms).order_by('account', 'id')
    if division:
        qs = qs.filter(division=division)

    records = list(qs.values('account', 'debit', 'credit', 'type', 'source_model',
                             'source_id', 'division', 'batch_id', 'note', 'ida'))

    if format == 'json':
        return json_lib.dumps({'period': f'{year}-{month:02d}', 'entries': records}, indent=2, default=str)

    if format == 'quickbooks_iif':
        lines = ['!TRNS\tTRNSTYPE\tDATE\tACCNT\tAMOUNT\tMEMO']
        lines.append('!SPL\tTRNSTYPE\tDATE\tACCNT\tAMOUNT\tMEMO')
        lines.append('!ENDTRNS')
        for rec in records:
            amt = (rec['debit'] or 0) - (rec['credit'] or 0)
            lines.append(f'TRNS\tGENERAL JOURNAL\t{period_start.strftime("%m/%d/%Y")}\t{rec["account"]}\t{amt:.2f}\t{rec.get("note", "")}')
            lines.append(f'SPL\tGENERAL JOURNAL\t{period_start.strftime("%m/%d/%Y")}\t{rec["account"]}\t{-amt:.2f}\t')
            lines.append('ENDTRNS')
        return '\n'.join(lines)

    if format == 'tab':
        lines = ['Account\tDebit\tCredit\tType\tDivision\tBatch\tNote']
        for rec in records:
            lines.append(f'{rec["account"]}\t{rec["debit"] or ""}\t{rec["credit"] or ""}\t{rec["type"] or ""}\t{rec["division"] or ""}\t{rec["batch_id"] or ""}\t{rec.get("note", "")}')
        return '\n'.join(lines)

    # Default: CSV
    lines = ['Account,Debit,Credit,Type,Division,Batch,Note']
    for rec in records:
        note = str(rec.get('note', '')).replace(',', ';').replace('"', "'")
        lines.append(f'{rec["account"]},{rec["debit"] or ""},{rec["credit"] or ""},{rec["type"] or ""},{rec["division"] or ""},{rec["batch_id"] or ""},"{note}"')
    return '\n'.join(lines)


# ---------------------------------------------------------------------------
# Tax summary by jurisdiction — for quarterly filing
# ---------------------------------------------------------------------------

def tax_summary_by_period(year: int, month: int, months: int = 1) -> list[dict]:
    """Summarize tax collected by jurisdiction for a given period.

    Small businesses file sales tax quarterly — they need total by state/jurisdiction.
    months=3 gives a quarterly view.

    Returns: [{jurisdiction, jurisdiction_name, tax_collected, invoice_count}]
    """
    from datetime import date
    import calendar

    InvoiceLine = dj_apps.get_model('transactions', 'InvoiceLine')

    period_start = date(year, month, 1)
    end_month = month + months - 1
    end_year = year
    while end_month > 12:
        end_month -= 12
        end_year += 1
    period_end = date(end_year, end_month + 1, 1) if end_month < 12 else date(end_year + 1, 1, 1)

    start_ms = int(calendar.timegm(period_start.timetuple()) * 1000)
    end_ms = int(calendar.timegm(period_end.timetuple()) * 1000)

    lines = InvoiceLine.objects.filter(
        dt_created__gte=start_ms, dt_created__lt=end_ms,
    ).values_list('tax', 'invoice_id')

    by_jurisdiction: dict[str, dict] = {}
    invoice_ids_by_jur: dict[str, set] = {}

    for tax_data, inv_id in lines:
        if not isinstance(tax_data, dict):
            continue
        jur = tax_data.get('jurisdiction', '') or tax_data.get('code', '') or 'unknown'
        tax_amt = Decimal(str(tax_data.get('amount', 0) or tax_data.get('sales_amount', 0) or 0))
        if tax_amt == 0:
            continue
        if jur not in by_jurisdiction:
            by_jurisdiction[jur] = {'tax_collected': Decimal('0'), 'jurisdiction_name': jur}
            invoice_ids_by_jur[jur] = set()
        by_jurisdiction[jur]['tax_collected'] += tax_amt
        invoice_ids_by_jur[jur].add(inv_id)

    return [
        {'jurisdiction': jur, 'jurisdiction_name': data['jurisdiction_name'],
         'tax_collected': float(data['tax_collected']),
         'invoice_count': len(invoice_ids_by_jur.get(jur, set()))}
        for jur, data in sorted(by_jurisdiction.items())
    ]


# ---------------------------------------------------------------------------
# Reconciliation flag — period-level "I verified this"
# ---------------------------------------------------------------------------

def mark_period_reconciled(year: int, month: int, reconciled_by: str = '') -> dict:
    """Mark a period as reconciled — user confirms GL export matches accounting package."""
    from apps.core.models.setting import Setting
    import time

    setting, _ = Setting.authorized_get_or_create(
        purpose='accounting_interface',
        parent_model='setting',
        defaults={'ida': 'accounting-interface', 'config': {}},
    )
    config = setting.config or {}
    reconciled = config.setdefault('reconciled_periods', {})
    key = f'{year}-{month:02d}'
    reconciled[key] = {
        'reconciled': True,
        'reconciled_by': reconciled_by,
        'dt_reconciled': int(time.time() * 1000),
    }
    setting.config = config
    setting.save(update_fields=['config'])
    return reconciled[key]


def get_reconciliation_status(year: int, month: int) -> dict:
    """Check if a period has been marked as reconciled."""
    from apps.core.models.setting import Setting
    try:
        setting = Setting.objects.get(purpose='accounting_interface', parent_model='setting')
        key = f'{year}-{month:02d}'
        return (setting.config or {}).get('reconciled_periods', {}).get(key, {'reconciled': False})
    except Setting.DoesNotExist:
        return {'reconciled': False}
