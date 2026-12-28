"""
Terms Ledger Service
====================

AUDIT DOCUMENTATION
-------------------
This module handles installment schedule calculation and ledger record creation.
It translates cash terms (Net 30, 2/10 Net 30, etc.) into concrete ledger
records with specific due dates and discount opportunities.

KEY CONCEPTS:

1. CASH TERMS → SCHEDULE → LEDGER RECORDS
   - Term defines: period_count, days_due, days_in_period, discount
   - Schedule splits invoice into dated installments
   - Ledger records track each installment's due amount and status

2. LEDGER VALUE CONVENTION
   - Invoice ledgers: POSITIVE values (money owed to company)
   - Cash ledgers: NEGATIVE values (money received from customer)
   - Net sum = Current receivables balance

3. MULTI-INSTALLMENT HANDLING
   - period_count > 1 splits invoice into equal parts
   - days_in_period staggers due dates
   - Rounding adjustment applied to last installment

4. EARLY PAYMENT DISCOUNT
   - discount_rate: Percentage discount (e.g., 0.02 = 2%)
   - days_discount: Days from invoice date discount is valid
   - Only applied to first installment of multi-pay terms

AUDIT TRAIL:
- Each ledger links to source invoice via invoice_id FK and parent_id
- Each ledger names its term by ida in `terms` (text, not an FK — Bill, 2026-10-22)
- value_original captures initial amount (never changes)
- value_available tracks current unpaid balance (decreases with cash)
- refs JSON captures additional relationship metadata

FINANCIAL COMPLIANCE:
- All monetary calculations use Decimal for precision
- Schedule shares must sum to exactly 1.0 (100%)
- Rounding differences go to last installment
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import List, Optional

from django.db import transaction

logger = logging.getLogger(__name__)


@dataclass
class ScheduleEntry:
    """
    A single installment in a installment schedule.
    
    AUDIT: This represents one ledger record to be created.
    - due: When this installment is due
    - share: Fraction of total (0-1), must sum to 1.0 across all entries
    - discount_due: Optional discount expiration date
    - discount_rate: Optional discount percentage (e.g., 0.02 = 2%)
    """
    due: datetime
    share: Decimal  # fraction of total (0-1)
    discount_due: Optional[datetime] = None
    discount_rate: Optional[Decimal] = None  # 0.02 for 2%


def compute_schedule(invoice_dt: datetime, total: Decimal, term) -> List[ScheduleEntry]:
    """
    Compute a installment schedule from a Term.
    
    AUDIT: This is the SCHEDULE CALCULATION function.
    It determines HOW MANY ledger records to create and WHEN each is due.
    
    BASE DATE SELECTION:
    - Default: Uses invoice_dt as the base for due date calculations
    - Override: If term.dt_begin is set, uses that fixed date instead
    - Use case: Terms like "Due Dec 8" or "3 cash_entries starting Dec 12"
    
    CALCULATION RULES:
    
    1. SINGLE INSTALLMENT (period_count <= 1):
       - One entry with share=1.0
       - Due date = base_dt + days_due
       - discount if days_discount and discount_rate are set
       
    2. MULTI-INSTALLMENT (period_count > 1):
       - N entries, each with share = 1/N
       - Due dates staggered by days_in_period
       - Discount only on first installment
       - Last share adjusted for rounding
    
    EXAMPLE: Net 30
    - period_count=1, days_due=30
    - Result: [ScheduleEntry(due=invoice_dt+30d, share=1.0)]
    
    EXAMPLE: 2/10 Net 30
    - period_count=1, days_due=30, days_discount=10, discount_rate=0.02
    - Result: [ScheduleEntry(due=invoice_dt+30d, share=1.0, 
                             discount_due=invoice_dt+10d, discount_rate=0.02)]
    
    EXAMPLE: 3-Pay Net 90
    - period_count=3, days_in_period=30
    - Result: [
        ScheduleEntry(due=invoice_dt+30d, share=0.3333),
        ScheduleEntry(due=invoice_dt+60d, share=0.3333),
        ScheduleEntry(due=invoice_dt+90d, share=0.3334)  # rounding adjustment
      ]
    
    EXAMPLE: Fixed date term (dt_begin=2008-12-12, period_count=3, days_in_period=30)
    - Result: [
        ScheduleEntry(due=2009-01-11, share=0.3333),
        ScheduleEntry(due=2009-02-10, share=0.3333),
        ScheduleEntry(due=2009-03-12, share=0.3334)
      ]
    
    Args:
        invoice_dt: Invoice date (fallback start of cash period)
        total: Invoice total (for documentation, not used in calculation)
        term: Term object with period_count, days_due, days_in_period, dt_begin, etc.
    
    Returns:
        List of ScheduleEntry objects defining the installment schedule
    """
    # Normalize dt to aware UTC; accept epoch seconds/ms as int/float
    if isinstance(invoice_dt, (int, float)):
        # Assume epoch milliseconds if large, else seconds
        try:
            num = float(invoice_dt)
            sec = (num / 1000.0) if num > 10_000_000 else num
            invoice_dt = datetime.fromtimestamp(sec, tz=timezone.utc)
        except Exception:
            invoice_dt = datetime.now(timezone.utc)
    # If naive datetime provided, force UTC
    if isinstance(invoice_dt, datetime) and invoice_dt.tzinfo is None:
        invoice_dt = invoice_dt.replace(tzinfo=timezone.utc)

    # AUDIT: Check for term-specific start date (dt_begin)
    # If term has dt_begin set, use it instead of invoice date for schedule calculation
    # This supports fixed-date terms like "Due Dec 8" or "3 cash_entries starting Dec 12"
    base_dt = invoice_dt
    dt_begin = getattr(term, 'dt_begin', None)
    if dt_begin is not None:
        # Convert date to datetime at midnight UTC
        if isinstance(dt_begin, date) and not isinstance(dt_begin, datetime):
            base_dt = datetime.combine(dt_begin, datetime.min.time(), tzinfo=timezone.utc)
        else:
            base_dt = dt_begin
            if base_dt.tzinfo is None:
                base_dt = base_dt.replace(tzinfo=timezone.utc)

    period_count = getattr(term, 'period_count', None) or 1
    days_due = getattr(term, 'days_due', None) or 0
    days_in_period = getattr(term, 'days_in_period', None) or days_due or 30
    days_discount = getattr(term, 'days_discount', None)
    discount_rate = getattr(term, 'discount_rate', None)
    day_cut_off_invoice = getattr(term, 'day_cut_off_invoice', None)
    day_cut_off_due = getattr(term, 'day_cut_off_due', None)

    entries: List[ScheduleEntry] = []

    if period_count <= 1:
        if day_cut_off_invoice and day_cut_off_due:
            # Cut-off day logic (wc2 pattern):
            # If invoice date is on or before the cut-off day, due on the
            # cut-off due day of the same month. If after, due on the
            # cut-off due day of the following month. No grace period.
            inv_day = base_dt.day
            inv_year = base_dt.year
            inv_month = base_dt.month
            if inv_day <= day_cut_off_invoice:
                due_month = inv_month
                due_year = inv_year
            else:
                due_month = inv_month + 1
                due_year = inv_year
                if due_month > 12:
                    due_month = 1
                    due_year += 1
            # Clamp due day to last day of target month
            import calendar
            last_day = calendar.monthrange(due_year, due_month)[1]
            due_day = min(day_cut_off_due, last_day)
            due = datetime(due_year, due_month, due_day, tzinfo=base_dt.tzinfo)
        else:
            due = base_dt + timedelta(days=days_due)
        disc_due = None
        disc_rate = None
        if days_discount and discount_rate:
            disc_due = base_dt + timedelta(days=days_discount)
            disc_rate = Decimal(str(discount_rate))
        entries.append(ScheduleEntry(due=due, share=Decimal('1'), discount_due=disc_due, discount_rate=disc_rate))
        return entries

    # Multi-installment
    share = (Decimal('1') / Decimal(str(period_count))).quantize(Decimal('0.0001'))
    for i in range(period_count):
        due = base_dt + timedelta(days=days_in_period * (i + 1))
        disc_due = None
        disc_rate = None
        if i == 0 and days_discount and discount_rate:
            disc_due = base_dt + timedelta(days=days_discount)
            disc_rate = Decimal(str(discount_rate))
        entries.append(ScheduleEntry(due=due, share=share, discount_due=disc_due, discount_rate=disc_rate))
    # Adjust last share to absorb rounding
    total_share = sum((e.share for e in entries), Decimal('0'))
    if total_share != Decimal('1'):
        diff = Decimal('1') - total_share
        entries[-1].share = (entries[-1].share + diff)
    return entries


def party_level(org_id=None, contact_id=None) -> int:
    """The security level a ledger row is stored at: that of the customer or vendor it is owed
    by or to, or of the person paid when it names no org.

    The writers set no level, so every row was stored at 0, which only an admin reads: once the
    receivables reports read rows as the caller's role shows them, every other employee saw
    nothing owed (L2c-022). A row that names no party is stored as any new record is.
    """
    from django.apps import apps as dj_apps
    from apps.core.services.access import new_record_level
    for label, pk in (('orgs.OrgBase', org_id), ('core.Contact', contact_id)):
        if pk:
            level = (dj_apps.get_model(label).objects.filter(pk=pk)
                     .values_list('security_level', flat=True).first())
            if level is not None:
                return int(level)
    return new_record_level('ledger')


def create_ledger_records(invoice_id, total: Decimal, term, strategy: str = 'records'):
    """
    Create ledgers for an invoice based on a term.
    
    AUDIT: This is the LEDGER CREATION function for invoices.
    It materializes a installment schedule into actual database records.
    
    WHAT GETS CREATED (strategy='records'):
    For each ScheduleEntry from compute_schedule():
    - One Ledger record with:
      - dt_due: When cash is due
      - dt_discount_due: When discount expires (if applicable)
      - discount_potential: Discount rate (e.g., 0.02)
      - value_original: Entry's share of total (immutable)
      - value_available: Same initially (decreases with cash)
      - parent_id: Invoice ID for audit trail
      - invoice_id: FK to Invoice for joins
      - terms: the Term's ida, for the audit trail
      - model_name: 'invoice' for type identification
      - source: 'AR' (Accounts Receivable)
      - refs: JSON with link metadata
    
    STRATEGY OPTIONS:
    - 'records': Create actual Ledger database records (default)
    - 'metadata': Store schedule in invoice.metadata only (no records)
    
    CONCURRENCY NOTE:
    This function does NOT handle concurrent access or cash_entries.
    Caller should wrap in a transaction if needed.
    
    Args:
        invoice_id: Invoice instance to create ledgers for
        total: Invoice total in Decimal
        term: Term instance (or its ida) defining the installment schedule; None = one
            instalment due now (a credit memo)
        strategy: 'records' to create Ledgers, 'metadata' to store in JSON
    
    Returns:
        List of created Ledger instances (empty if strategy='metadata')
    """
    from django.apps import apps as dj_apps
    Ledger = dj_apps.get_model('accounts', 'Ledger')

    # AUDIT: Calculate invoice date from invoice or use current time
    # Accept epoch ms from API calls; normalize to UTC datetime
    if isinstance(term, str):
        term = term_by_ida(term)
    inv_dt = getattr(invoice_id, 'dt_created', None)
    schedule = compute_schedule(inv_dt if inv_dt is not None else datetime.now(timezone.utc), total, term)
    created = []
    
    if strategy == 'metadata':
        # AUDIT: Alternative strategy - store schedule in invoice metadata
        # This avoids creating ledger records but loses aging tracking
        meta = getattr(invoice_id, 'metadata', {}) or {}
        terms_meta = meta.get('terms') or {}
        terms_meta['schedule'] = [
            {
                'due': int(e.due.timestamp()),
                'share': str(e.share),
                'discount_due': int(e.discount_due.timestamp()) if e.discount_due else None,
                'discount_rate': str(e.discount_rate) if e.discount_rate is not None else None,
            }
            for e in schedule
        ]
        meta['terms'] = terms_meta
        invoice_id.metadata = meta
        invoice_id.save(update_fields=['metadata'])
        return created

    # ==========================================================================
    # STRATEGY: 'records' - Create actual Ledger database records
    # ==========================================================================
    # AUDIT: Each schedule entry becomes one Ledger record
    # The refs JSON provides additional audit linkage
    instalments = allocate_instalments(total, schedule)
    for e, value in zip(schedule, instalments):
        # value is this instalment's exact cents; the parts add up to the document total.
        
        # AUDIT: refs JSON captures relationship metadata for queries
        inv_id = getattr(invoice_id, 'id')
        org_id = getattr(invoice_id, 'customer_id', None)
        refs = {
            'links': {
                'parent': {'model': 'invoice', 'id': inv_id},
                'org': {'id': org_id},
            }
        }
        
        # AUDIT: Create ledger with full audit trail
        obj = Ledger(
            dt_due=e.due,                          # When cash is due
            dt_discount_due=e.discount_due,        # When discount expires
            discount_potential=float(e.discount_rate) if e.discount_rate is not None else None,
            model_name='invoice',                  # Source document type
            source='AR',                           # Accounts Receivable
            parent_id=inv_id,                      # Source document ID
            org_id=org_id,                         # Org FK for indexed queries
            invoice=invoice_id,                    # FK for joins
            terms=term.ida if term else '',        # Term ida for audit trail
            value_original=float(value),           # Initial amount (immutable)
            value_available=float(value),          # Current unpaid (mutable)
            refs=refs,                             # Additional metadata
            security_level=party_level(org_id),
        )
        obj.save()
        created.append(obj)
    return created


def company_default_term_ida() -> str:
    """company profile config.receivables.default_term — the Term a document
    uses when it names none."""
    from django.apps import apps as dj_apps
    Setting = dj_apps.get_model('core', 'Setting')
    company = Setting.objects.filter(purpose='wc:company_profile', is_active=True).first()
    receivables = (company.config or {}).get('receivables') if company and isinstance(company.config, dict) else None
    return (receivables or {}).get('default_term') or ''


def term_by_ida(ida: str):
    """The active Term named by ``ida`` (case-insensitive), or None."""
    from django.apps import apps as dj_apps
    return dj_apps.get_model('accounts', 'Term').objects.filter(
        ida__iexact=(ida or '').strip(), is_active=True).first()


def named_term_ida(value) -> str:
    """The ida a record's ``terms`` should store for ``value`` — the active Term's own
    spelling (n30 → N30). Empty stays empty: the company default applies. Anything else
    raises ValueError with the coaching the save door hands back (Bill, 2026-10-22: terms
    are text, so the text is checked where it is written)."""
    ida = (value or '').strip()
    if not ida:
        return ''
    term = term_by_ida(ida)
    if term is None:
        from django.apps import apps as dj_apps
        valid = list(dj_apps.get_model('accounts', 'Term').objects.filter(is_active=True)
                     .order_by('ida').values_list('ida', flat=True))
        raise ValueError(f'"{ida}" is not a term. Terms are named by ida: '
                         f'{", ".join(valid) or "(no active Term records — add one first)"}.')
    return term.ida


def resolve_term(document):
    """The Term a document's money is due under — one resolver for AR and AP.

    A document names its term by **name** — ``terms`` holds a Term ida (N30,
    2pct10N30, ...), as WC2 did (Bill, 2026-09-20). The name is what is populated (31
    invoices to 2 in wc_demo) and the only key that survives moving between databases:
    an id is local to one, while N30 means N30 on the desktop and in the cloud alike.
    There is no FK (Bill, 2026-10-22: "Users will not think in terms of FK for terms").
    No name and no default raises: a document never silently gets no due date.

    Both sides must read the same fields or the same document ages differently depending
    on which one you ask. AP was reading only the FK and AR only the ida (mine, 4f538b6,
    2026-09-20), and in wc_demo the ida is the populated one — 31 invoices to 2 — so
    every AP schedule was quietly falling back to a default.
    """
    ida = (getattr(document, 'terms', None) or '').strip() or company_default_term_ida()
    label = getattr(document, 'ida', None) or getattr(document, 'pk', '?')
    if not ida:
        raise ValueError(
            f'{label} has no terms and the company profile has no config.receivables.default_term.')
    resolved = term_by_ida(ida)
    if resolved is None:
        raise ValueError(f'{label} terms "{ida}" is not an active Term record.')
    return resolved



def allocate_instalments(total: Decimal, schedule) -> List[Decimal]:
    """Split a total into instalment amounts that add up to it exactly.

    compute_schedule returns shares (0.3333 / 0.3333 / 0.3334). Multiplying each by the
    total and rounding independently does not add back: 118.20 became 39.40 + 39.40 +
    39.41 = 118.21, a cent more than the invoice (found 2026-09-20, the first time a
    multi-part term was ever exercised). Allocate the cents instead and let the last part
    carry the remainder — the same rule the totals engine uses to spread a document
    discount across lines (Bill, 2026-09-19).
    """
    from apps.transactions.services.pricing.totals_compute import _allocate

    # Allocate on the term's own shares. 300.00 over three parts comes out
    # 99.99 / 99.99 / 100.02 — Bill, 2026-09-20: "the rounding variance of a few cents is
    # understandable by most people." The defect was the parts not adding up to the
    # document, not their being uneven, and allocating on the real shares also keeps a
    # genuinely unequal term (30/70) saying what it means.
    return _allocate(Decimal(str(total)), [Decimal(str(e.share)) for e in schedule])


def settlement_days(org_id, model_name: str = 'invoice') -> List[int]:
    """Days from an instalment's due date to the day the document was settled.

    The schedule comes from the ledger (each part has its own due date, which is what
    ledgers are for) and the settlement date from the document's application events. It
    read Ledger.dt_applied until 2026-09-20 — a field nothing ever set, so it measured
    nothing and every customer scored 0, which reads as "pays exactly on the due date".

    Lived in two places (ledger_balance and org_metrics), broken identically in both.
    """
    from django.apps import apps as dj_apps

    Ledger = dj_apps.get_model('accounts', 'Ledger')
    DocModel = dj_apps.get_model('transactions', 'Invoice' if model_name == 'invoice' else 'Receipt')
    org_field = 'customer_id' if model_name == 'invoice' else 'vendor_id'

    due_by_doc = {}
    for parent_id, dt_due in Ledger.objects.filter(
        org_id=org_id, model_name=model_name, dt_due__isnull=False,
    ).values_list('parent_id', 'dt_due'):
        if parent_id is None:
            continue
        due_d = dt_due.date() if hasattr(dt_due, 'date') else dt_due
        if parent_id not in due_by_doc or due_d > due_by_doc[parent_id]:
            due_by_doc[parent_id] = due_d        # settled means the last instalment

    from datetime import datetime as _dt, timezone as _tz
    days = []
    for doc in DocModel.objects.filter(
        pk__in=list(due_by_doc), **{org_field: org_id},
    ):
        events = [e for e in (getattr(doc, 'events', None) or [])
                  if isinstance(e, dict) and e.get('kind') == 'cash-application' and e.get('dt')]
        if not events:
            continue
        if Decimal(str((doc.totals or {}).get('balance') or 0)) > Decimal('0.005'):
            continue                              # not settled; it says nothing about speed
        settled = _dt.fromtimestamp(max(int(e['dt']) for e in events) / 1000, tz=_tz.utc).date()
        days.append((settled - due_by_doc[doc.pk]).days)
    return days


@transaction.atomic      # the old rows go only if the new ones are written
def apply_terms_for_invoice(invoice, total: Optional[Decimal] = None, term=None, strategy: str = 'records', replace: bool = False):
    """
    Idempotent helper to materialize ledgers when terms are present or applied.
    
    AUDIT: This is the HIGH-LEVEL API for invoice ledger creation.
    It handles term resolution, total calculation, and optional cleanup.
    
    IDEMPOTENCY:
    - If replace=True, deletes existing ledgers before creating new ones
    - Safe to call multiple times with replace=True
    
    TERM RESOLUTION (if term not provided):
    Term: resolve_term() — invoice.terms (a Term ida), else the company
    default term; raises when neither resolves.
    
    TOTAL RESOLUTION (if total not provided):
    1. Check invoice.total.total or invoice.total.amount
    2. Fallback: Aggregate invoice lines
    3. Zero: no rows; with money settled on it, one row holding that money as a credit
    
    Args:
        invoice: Invoice instance to process
        total: Optional Decimal total (calculated if not provided)
        term: Optional Term instance (resolved from invoice if not provided)
        strategy: 'records' or 'metadata' (passed to create_ledger_records)
        replace: If True, delete existing ledgers first
    
    Returns:
        List of created Ledger instances (may be empty)
    """
    from django.apps import apps as dj_apps
    from decimal import Decimal as D
    Ledger = dj_apps.get_model('accounts', 'Ledger')

    # Resolve total — JSON envelope is the single source of truth.
    if total is None:
        totals_map = getattr(invoice, 'totals', None) or {}
        if totals_map.get('total') is None:
            # Not zero: never computed. Its rows are left as they are.
            logger.error("terms_ledger: invoice %s has no totals.total in JSON envelope. "
                         "Run update_sell_cost_totals() to repair.", getattr(invoice, 'id', '?'))
            return []
        total = D(str(totals_map['total']))

    # AUDIT: replace=True provides idempotency by clearing this invoice's own
    # ledgers. Cash ledgers also carry invoice_id; they belong to the cash.
    if replace:
        Ledger.objects.filter(invoice_id=getattr(invoice, 'id'), model_name='invoice').delete()
    if not total and not settled_on(invoice):
        return []                              # it asks for nothing and holds nothing
    if total <= 0:
        # A credit memo, or a total of 0 with money settled on it (Bill, 2026-12-20, Q416): one
        # ledger, available immediately — no schedule to wait on
        term = None
    elif term is None:
        term = resolve_term(invoice)
    records = create_ledger_records(invoice_id=invoice, total=total, term=term, strategy=strategy)
    allocate_received(invoice)
    return records


@transaction.atomic      # the old rows go only if the new ones are written
def apply_terms_for_payable(receipt, total=None, replace: bool = True):
    """Payables work like receivables (Bill, 2026-09-19): each payable creates ledger
    rows with a due date, so AP has a water level the same way AR does.

    A receipt is the vendor's bill. Its vendor and terms come from the purchase it
    belongs to. Rows carry model_name 'receipt', source 'AP', and a positive value:
    what we owe. Payments (cash-out) reduce value_available through allocate_paid.

    A receipt with no lines is a draft: no payable, no ledger row. The money always
    comes from the lines, so every payable dollar is traceable.
    """
    from decimal import Decimal as D
    from django.apps import apps as dj_apps
    Ledger = dj_apps.get_model('accounts', 'Ledger')

    if total is None:
        # The payable's money always comes from its own lines (Bill, 2026-09-19).
        # vendor_invoice_amount is the vendor's claim, reconciled against this — never a total.
        total = D(str((getattr(receipt, 'totals', None) or {}).get('total') or 0))
    if replace:
        Ledger.objects.filter(parent_id=receipt.pk, model_name='receipt').delete()
    if not total and not settled_on(receipt):
        return []                              # nothing owed, nothing paid

    # A receipt is a transaction: it carries its own vendor and terms (inherited from
    # the purchase it receives against when it is created).
    vendor_id = getattr(receipt, 'vendor_id', None)
    # The payee: the vendor org, else the receipt's contact (Bill, 2026-10-22: a Small-Sting is
    # owed to the person who filed it, not their org). An inventory adjustment is never owed.
    contact_id = None
    if not vendor_id and getattr(receipt, 'source_type', None) != 'inventory-adjustment':
        contact_id = getattr(receipt, 'contact_id', None)
    if not vendor_id and not contact_id:
        # Nothing is owed to nobody. A receipt with no payee is an internal movement
        # (or an unfinished draft), and an AP row with no payee hides in every report
        # that groups by payee (Bill, 2026-09-20).
        logger.info("[terms_ledger] receipt %s has no vendor or payee contact — no payable",
                    getattr(receipt, 'ida', None) or getattr(receipt, 'pk', None))
        return []
    payee = {'org': {'id': vendor_id}} if vendor_id else {'contact': {'id': contact_id}}
    dt = getattr(receipt, 'dt_received', None) or getattr(receipt, 'dt_created', None)
    from datetime import datetime, timezone as _tz
    if isinstance(dt, int):
        dt = datetime.fromtimestamp(dt / 1000, _tz.utc)
    schedule = compute_schedule(dt or datetime.now(_tz.utc), total,
                                # total 0 with money paid on it: one row, the vendor's credit (Q416)
                                resolve_term(receipt) if total else None)

    created = []
    for e, value in zip(schedule, allocate_instalments(total, schedule)):
        obj = Ledger(
            dt_due=e.due,
            dt_discount_due=e.discount_due,
            discount_potential=float(e.discount_rate) if e.discount_rate is not None else None,
            model_name='receipt',
            source='AP',
            parent_id=receipt.pk,
            org_id=vendor_id,
            contact_id=contact_id,
            security_level=party_level(vendor_id, contact_id),
            value_original=float(value),
            value_available=float(value),
            refs={'links': {'parent': {'model': 'receipt', 'id': receipt.pk},
                            **payee,
                            getattr(receipt, 'parent_model', None) or 'source':
                                {'id': getattr(receipt, 'parent_id', None)}}},
        )
        obj.save()
        created.append(obj)
    allocate_paid(receipt)
    return created


def settled_on(document):
    """The money settled on an invoice (received) or a receipt (paid), adjustments included."""
    t = getattr(document, 'totals', None) or {}
    return sum((Decimal(str(t.get(k) or 0)) for k in ('received', 'paid', 'adjusted')), Decimal('0'))


def _zero_total_row_is_wrong(document, ledgers) -> bool:
    """A document of total 0 has one row while money is settled on it and none otherwise, so money
    applied to it or taken back off it makes or removes the row: there is nothing to spread."""
    total = (getattr(document, 'totals', None) or {}).get('total')
    return total is not None and not Decimal(str(total)) and len(ledgers) != bool(settled_on(document))


def allocate_paid(receipt) -> None:
    """Spread what has been paid over the payable's ledgers, earliest due first,
    so Σ receipt ledgers = the receipt's balance. The AP mirror of allocate_received."""
    from decimal import Decimal as D
    from django.apps import apps as dj_apps
    Ledger = dj_apps.get_model('accounts', 'Ledger')
    remaining = settled_on(receipt)
    ledgers = list(Ledger.objects.filter(parent_id=receipt.pk, model_name='receipt').order_by('dt_due', 'id'))
    if _zero_total_row_is_wrong(receipt, ledgers):
        apply_terms_for_payable(receipt)
        return
    for i, ledger in enumerate(ledgers):
        original = D(str(ledger.value_original or 0))
        last = i == len(ledgers) - 1
        if last:
            take = remaining
        elif original == 0 or remaining == 0 or (original > 0) != (remaining > 0):
            take = D('0')
        else:
            take = min(abs(original), abs(remaining)) * (1 if original > 0 else -1)
        remaining -= take
        available = float(original - take)
        if ledger.value_available != available:
            ledger.value_available = available
            ledger.save(update_fields=['value_available'])


def allocate_received(invoice) -> None:
    """Spread what has been settled over the invoice's ledgers, earliest due first.

    Each ledger's value_available = value_original − its share, so
    Σ invoice ledgers = the invoice's balance, always. When more was settled than
    the invoice asked (an overpayment, or a return taken against it), the last
    ledger carries the credit as a negative value: that is money available to the
    customer, and it must show in the ledger, never nowhere (Bill, 2026-09-19).
    """
    from django.apps import apps as dj_apps
    from decimal import Decimal as D
    Ledger = dj_apps.get_model('accounts', 'Ledger')

    remaining = settled_on(invoice)
    ledgers = list(Ledger.objects.filter(
        invoice_id=invoice.pk, model_name='invoice',
    ).order_by('dt_due', 'id'))
    if _zero_total_row_is_wrong(invoice, ledgers):
        apply_terms_for_invoice(invoice, replace=True)
        return
    for i, ledger in enumerate(ledgers):
        original = D(str(ledger.value_original or 0))
        last = i == len(ledgers) - 1
        if last:
            take = remaining                      # the last row carries any credit
        elif original == 0 or remaining == 0 or (original > 0) != (remaining > 0):
            take = D('0')
        else:
            take = min(abs(original), abs(remaining)) * (1 if original > 0 else -1)
        remaining -= take
        available = float(original - take)
        if ledger.value_available != available:
            ledger.value_available = available
            ledger.save(update_fields=['value_available'])


def cash_date(cash) -> Optional[datetime]:
    """When this cash moved: its dt_cash, else when its record was made. A ledger row is an echo, so
    its date is the primary record's, never the time of the save that rebuilt it (2026-12-19). While a
    cash is being saved the date may still be the text that was sent: read as its column stores it."""
    if getattr(cash, 'dt_cash', None):
        return cash._meta.get_field('dt_cash').get_prep_value(cash.dt_cash)
    made = getattr(cash, 'dt_created', None)          # epoch ms, UTC
    return datetime.fromtimestamp(made / 1000, timezone.utc) if made else None


def cash_account_of(cash, invoice=None) -> Optional[tuple]:
    """Whose account a cash's ledger row is on: (source, org_id, contact_id), or None when it is on
    nobody's. Cash paid out against a payable — a prepayment, or a receipt's payment — is the
    payee's credit (AP), whatever customer it names. Any other cash is the customer's (AR): its own,
    else its invoice's. Cash received that names only a vendor, a refund, is that vendor's, and AR too:
    journalize_cash credits accounts_receivable for all cash received. Cash received that names no one
    is AR with org_id None. Cash paid out for an expense is owed by nobody and to nobody, so it has no
    row (Bill, 2026-12-20, Q417; it read as money owed to us), also when it names a customer: the ledger
    says what the GL says (journalize.cash_out_side).
    Cash that holds no money — empty, declined, a card not yet charged — credits no one."""
    from .journalize import cash_out_side
    if not cash.holds_money:
        return None
    paid_out = bool(cash.amount) and cash.is_paid_out
    if paid_out:
        side = cash_out_side(cash)
        if side == 'expense':
            return None
        if side == 'payable':
            contact_id = None if cash.vendor_id else cash.contact_id
            return ('AP', cash.vendor_id, contact_id) if cash.vendor_id or contact_id else None
    org_id = cash.customer_id or getattr(invoice, 'customer_id', None)
    if paid_out:
        return ('AR', org_id, None) if org_id else None
    return 'AR', org_id or cash.vendor_id, None


def customers_cash(org_id) -> list:
    """The cash on an org's receivables account: received from them, and paid out to them (a refund).
    The filter only narrows the search; cash_account_of decides. Its ledger rows, the customer's
    unapplied total and their summary all read this one answer."""
    from django.apps import apps as dj_apps
    from django.db.models import Q
    Cash = dj_apps.get_model('transactions', 'Cash')
    named = (Cash.objects.filter(Q(customer_id=org_id) | Q(customer_id__isnull=True, invoice__customer_id=org_id)
                                 | Q(vendor_id=org_id)).select_related('invoice').order_by('pk'))
    return [cash for cash in named if cash_account_of(cash, cash.invoice) == ('AR', org_id, None)]


def record_cash(invoice, amount: Decimal, dt_paid, cash=None, gl_account_id=None):
    """
    Create a cash ledger with NEGATIVE value to offset invoice ledgers.
    
    AUDIT: This creates the CounterbalancING side of the A/R ledger.
    
    ACCOUNTING PRINCIPLE:
    - Invoice ledgers have POSITIVE values (money owed TO us)
    - Cash ledgers have NEGATIVE values (money received FROM customer)
    - Sum of all ledgers = Current A/R balance
    
    Example:
    - Invoice for $1,000: Ledger.value_original = +1000
    - Cash of $600:    Ledger.value_original = -600
    - Balance =           +400 (still owed)
    
    WHY NEGATIVE VALUES:
    The sign convention allows simple aggregation:
    - SUM(value_available) = Current balance
    - No need for separate "debit" vs "credit" fields
    - Easy to validate: invoice total = -cash total when fully paid
    
    LINKAGE:
    - parent_id → Cash record ID
    - invoice_id → Invoice being paid (FK for allocation)
    - model_name → 'cash' for type identification
    
    Args:
        invoice: Invoice instance being paid
        amount: what of it is not applied, as money moved (Cash.signed_available)
        dt_paid: Datetime of cash receipt
        cash: Optional Cash instance for audit linkage
        gl_account_id: Optional GL account for FX variance posting
    
    Returns:
        Created Ledger instance with negative value: the customer's credit, or the vendor's when the
        cash was paid out against a payable. None for cash that is on nobody's account.
    """
    from django.apps import apps as dj_apps
    Ledger = dj_apps.get_model('accounts', 'Ledger')
    
    # AUDIT: Extract cash ID for linkage
    pid = getattr(cash, 'id', None)
    
    # AUDIT: refs JSON provides alternative query path for cash lookups
    account = cash_account_of(cash, invoice) if cash else ('AR', getattr(invoice, 'customer_id', None), None)
    if account is None:
        return None
    source, org_id, contact_id = account
    refs = {
        'links': {
            'parent': {'model': 'cash', 'id': pid},
            'org': {'id': org_id},
            **({'contact': {'id': contact_id}} if contact_id else {}),
        }
    }
    # As money moved: a receivable is positive and the cash received against it, positive, is turned. A
    # payable is positive too, and cash paid out is negative already: the credit it is.
    sign = 1 if source == 'AP' else -1
    
    # AUDIT: Ensure Decimal type for precision
    val = (amount if isinstance(amount, Decimal) else Decimal(str(amount)))

    # WC2: origValue = -amount (immutable), unAppliedValue = -available (tracks applications)
    # `amount` passed here is cash.signed_available (from on_cash_save).
    # value_original uses the full amount for the immutable record.
    original_amount = cash.signed_amount if cash else val

    obj = Ledger(
        dt_recorded=dt_paid,                       # When cash was recorded
        model_name='cash',                      # Source document type
        source=source,                             # 'AR' the customer's, 'AP' the vendor's
        parent_id=pid,                             # Cash record ID
        org_id=org_id,                             # Org FK for indexed queries
        contact_id=contact_id,                     # A payee who is a person
        invoice=invoice,                           # FK to Invoice for allocation
        value_original=float(sign * original_amount),  # Original cash amount (refund cash → positive)
        value_available=float(sign * val),         # Current unapplied (tracks applications)
        refs=refs,                                 # Additional metadata
        gl_account=gl_account_id,                  # GL account for FX variance
        security_level=party_level(org_id, contact_id),
    )
    obj.save()
    return obj


def expected_ledger_rows(document, model_name: str, term=None) -> int:
    """How many ledger rows a document's terms call for — the count the writers create.

    Bill, 2026-09-26: rows per document = instalments of its terms, open or paid (a paid
    instalment keeps its row at 0). Invoice: a credit memo (total < 0) → one; else one per
    schedule entry. Receipt: no vendor → none; else one per entry. Either with total 0: none, or
    one while money is settled on it (Bill, 2026-12-20, Q416).
    """
    from decimal import Decimal as D
    total = D(str((getattr(document, 'totals', None) or {}).get('total') or 0))
    if not total and not settled_on(document):
        return 0
    if model_name == 'invoice':
        if total <= 0:
            return 1
        dt = getattr(document, 'dt_created', None)
    else:
        if not getattr(document, 'vendor_id', None):
            return 0
        if not total:
            return 1
        dt = getattr(document, 'dt_received', None) or getattr(document, 'dt_created', None)
    if isinstance(dt, (int, float)):
        dt = datetime.fromtimestamp(dt / 1000, timezone.utc)
    return len(compute_schedule(dt or datetime.now(timezone.utc), total, term or resolve_term(document)))
