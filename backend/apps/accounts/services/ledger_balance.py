"""
Ledger Balance Service
======================

AUDIT DOCUMENTATION
-------------------
This module is a core component of the financial system, responsible for
maintaining accurate, real-time org financial balances. All functions here
directly impact accounts receivable/payable reporting and credit decisions.

FINANCIAL INTEGRITY RULES:
1. Ledger Sum MUST equal Invoice Balances minus Cash Available
   Formula: Σ(ledger.value_available) = Σ(invoice.balance_due) - Σ(cash.available)
   
2. Aging buckets MUST sum to total balance due
   Formula: future + current + period_1 + period_2 + period_3 = balance_due

3. Credit available = Credit limit - Balance due (never negative)

AUDIT TRAIL:
- All ledger records link to source documents via parent_id + model_name
- Invoice ledgers: positive value_available (money owed TO us)
- Cash ledgers: negative value_available (money received FROM customer)
- Each ledger tracks original value vs current available (for partial payments)

RECONCILIATION:
- balance_checker.check_cash validates balances against the journal (reconcile_financials)
- Discrepancies are logged and flagged for review
- rebuild_org_ledgers() recreates all records from source documents

Key methods:
- update_org_balances: Recalculates aging buckets from ledger records
- refresh_org_balances: The same for every org a saved or deleted document touches
- on_invoice_save: Creates ledger records and updates balances
- on_cash_save: Creates cash ledger and updates balances
- rebuild_org_ledgers: Complete ledger reconstruction from source documents
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timedelta
from django.core.exceptions import ValidationError
from django.utils import timezone
from decimal import Decimal
from typing import TYPE_CHECKING, Optional, Dict, Any

from django.db import models, transaction
from django.apps import apps as dj_apps
from pydantic import ValidationError as PydanticValidationError

from apps.accounts.services.aging import age_group, days_late
from apps.accounts.services.gl_defaults import get_invoice_cash_staging_defaults
from apps.core.models.pending import LEDGER_SYNC_PURPOSE
from apps.core.services.door import Refused

if TYPE_CHECKING:
    from apps.orgs.models import OrgBase


def calculate_aging_buckets(org_id: str, as_of_date: Optional[date] = None,
                            model_name: Optional[str] = None) -> Dict[str, Decimal]:
    """
    Calculate aging buckets for an org based on ledger records.
    
    AUDIT: This is the core aging calculation. All aging reports derive from this.
    
    CALCULATION LOGIC:
    1. Query all ledger records with non-zero value_available for org
    2. For each ledger, calculate days_past_due = as_of_date - dt_due
    3. Assign value to appropriate bucket based on days_past_due
    4. Sum all buckets to get total
    
    VALIDATION:
    - Returns Decimal values for precision (avoid float rounding errors)
    - Handles null dt_due by treating as "current" (conservative approach)
    - Total must equal sum of all buckets
    
    Args:
        org_id: The org's identifier (customer_id, vendor_id, etc.)
        as_of_date: Date to calculate aging from (defaults to today)
    
    Returns:
        Dict with keys: future, current, period_1, period_2, period_3, total
        All values are Decimal for financial precision.
    """
    Ledger = dj_apps.get_model('accounts', 'Ledger')
    
    if as_of_date is None:
        as_of_date = date.today()
    
    # Initialize buckets with Decimal for financial precision
    # AUDIT: Using Decimal prevents floating-point rounding errors in financial calculations
    buckets = {
        'future': Decimal('0'),
        'current': Decimal('0'),
        'period_1': Decimal('0'),
        'period_2': Decimal('0'),
        'period_3': Decimal('0'),
    }
    
    # ==========================================================================
    # LEDGER QUERY STRATEGY
    # ==========================================================================
    # Primary: Query via org FK (indexed, fast)
    # Fallback: Query via refs JSON path for legacy records
    # ==========================================================================
    
    # Query all non-zero ledger records for this org using the org FK
    ledgers = Ledger.objects.filter(
        value_available__isnull=False,
        org_id=org_id,
        **({'model_name': model_name} if model_name else {}),
    ).exclude(
        value_available=0
    ).values('dt_due', 'value_available')
    
    # Fallback: try JSON path for legacy records without org FK
    if not ledgers.exists():
        ledgers = Ledger.objects.filter(
            value_available__isnull=False,
            refs__links__org__id=org_id,
            **({'model_name': model_name} if model_name else {}),
        ).exclude(
            value_available=0
        ).values('dt_due', 'value_available')
    
    for ledger in ledgers:
        dt_due = ledger['dt_due']
        value = Decimal(str(ledger['value_available'] or 0))
        
        buckets[age_group(days_late(dt_due, as_of_date))] += value

    # Calculate total
    buckets['total'] = sum(buckets.values())
    
    return buckets


def open_documents_aging(org_id, role: str, as_of_date: Optional[date] = None) -> Dict[str, Decimal]:
    """What an org's stored aging is made of: a customer's open invoices, a vendor's open receipts.
    Unapplied cash is shown apart (deposits.unapplied)."""
    return calculate_aging_buckets(
        org_id, as_of_date, model_name={'customer': 'invoice', 'vendor': 'receipt'}.get(role))


def store_aging(role, buckets: Dict[str, Decimal]) -> None:
    """Write aging where the screens read it: financial.<customer|vendor>.balances and .aging."""
    role.balances.due = float(buckets['total'])
    role.balances.current = float(buckets['current'] + buckets['future'])
    for group in ('future', 'period_1', 'period_2', 'period_3'):
        setattr(role.aging, group, float(buckets[group]))


def _sale_dt_ms(doc) -> int:
    """When a sale (or purchase) happened: dt_approved if set, else dt_created (UTC epoch ms)."""
    return int(getattr(doc, 'dt_approved', 0) or 0) or int(getattr(doc, 'dt_created', 0) or 0)


def compute_period_totals(docs, keys=('amount', 'margin')):
    """Σ totals[key] by period — month-to-date, year-to-date, last calendar year,
    lifetime — from the source documents. Periods are calendar, in UTC."""
    from datetime import timezone as _tz
    now = datetime.now(_tz.utc)
    month0 = int(datetime(now.year, now.month, 1, tzinfo=_tz.utc).timestamp() * 1000)
    year0 = int(datetime(now.year, 1, 1, tzinfo=_tz.utc).timestamp() * 1000)
    last0 = int(datetime(now.year - 1, 1, 1, tzinfo=_tz.utc).timestamp() * 1000)
    out = {k: {'mtd': Decimal('0'), 'ytd': Decimal('0'), 'last_year': Decimal('0'), 'lifetime': Decimal('0')} for k in keys}
    last = None
    for doc in docs:
        t = doc.totals or {}
        dt = _sale_dt_ms(doc)
        for k in keys:
            v = Decimal(str(t.get(k) or 0))
            out[k]['lifetime'] += v
            if dt >= year0:
                out[k]['ytd'] += v
                if dt >= month0:
                    out[k]['mtd'] += v
            elif dt >= last0:
                out[k]['last_year'] += v
        if last is None or dt > last[0]:
            last = (dt, Decimal(str(t.get('amount') or 0)))
    return out, last


def _cash_outside_its_own_range(cash):
    """``available`` must lie between zero and ``amount``, inclusive. Message, or None.

    An **invariant**, deliberately not a recomputation. A -60.00 payment cannot have
    -120.00 still available: that is more unspent than the payment ever held, and it is
    wrong whatever formula produced it.

    A checker that instead recomputed ``available`` the way the writer computes it would
    agree with the writer and report clean — which is exactly what happened.
    ``refresh_cash_available`` subtracted AP applications where it had to add them, every
    AP payment drove the figure further from zero, and ``in_step`` said *in step* for as
    long as the bug lived, because it compared receipt balances to ledger echoes and never
    looked at the cash at all (recheck 3, both assessors, 2026-09-20).

    This fires on the first payment applied, knowing nothing about how available is derived.
    """
    amount = Decimal(str(cash.amount or 0))
    available = Decimal(str(cash.available or 0))
    if not amount or not available:
        return None
    if (available > 0) != (amount > 0) or abs(available) > abs(amount):
        return (f"cash {cash.ida or cash.pk}: available {available} lies outside 0..{amount} "
                f"— more unapplied than the payment ever held")
    return None


def compute_vendor_summary(org_id):
    """What we owe this vendor beside its ledger echo (FinSummary, AP side)."""
    from apps.accounts.services.journalize import settles_payable
    from common.schemas.org_aspects import FinSummary
    from datetime import timezone as _tz
    Ledger = dj_apps.get_model('accounts', 'Ledger')
    Receipt = dj_apps.get_model('transactions', 'Receipt')
    Cash = dj_apps.get_model('transactions', 'Cash')
    cent = Decimal('0.01')
    mismatches = []

    payable = Decimal('0')
    payable_ledger = Decimal('0')
    # A receipt is a transaction: it carries its vendor, as an invoice carries its customer.
    for rec in Receipt.objects.filter(vendor_id=org_id):
        balance = Decimal(str((rec.totals or {}).get('balance') or 0))
        echo = Decimal(str(Ledger.objects.filter(parent_id=rec.pk, model_name='receipt')
                           .aggregate(s=models.Sum('value_available'))['s'] or 0))
        payable += balance
        payable_ledger += echo
        if balance.quantize(cent) != echo.quantize(cent):
            mismatches.append(f"receipt {rec.ida or rec.pk}: balance {balance.quantize(cent)}, ledger {echo.quantize(cent)}")

    unapplied = Decimal('0')
    for cash in Cash.objects.filter(vendor_id=org_id):
        # in_step was blind to the cash side entirely on AP, so the summary could report
        # itself in step while net was wrong by twice every payment.
        out_of_range = _cash_outside_its_own_range(cash)
        if out_of_range:
            mismatches.append(out_of_range)
        if cash.amount and cash.amount < 0 and settles_payable(cash):     # an expense is nobody's credit
            # A seam: cash carries the direction of flow, so a payment out is negative and
            # so is what remains of it. `payable` above is positive — what we owe — so the
            # sign is flipped here to subtract like with like (Bill, 2026-09-20: "we flip
            # the AP sign where it meets cash"). Marked because an unmarked seam is where
            # this class of bug lives: refresh_cash_available subtracted where it should
            # have added, and every AP payment inflated this figure and `net` with it.
            available = abs(Decimal(str(cash.available or 0)))
            unapplied += available
            echo = -Decimal(str(Ledger.objects.filter(model_name='cash', parent_id=cash.pk)
                                .aggregate(s=models.Sum('value_available'))['s'] or 0))
            if available.quantize(cent) != echo.quantize(cent):
                mismatches.append(f"cash {cash.ida or cash.pk}: available {available.quantize(cent)}, "
                                  f"ledger {echo.quantize(cent)}")

    return FinSummary(
        payable=float(payable), payable_ledger=float(payable_ledger),
        unapplied_payments=float(unapplied),
        net=float(payable - unapplied), in_step=not mismatches, mismatches=mismatches[:50],
        dt_computed=datetime.now(_tz.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
    )


def compute_org_summary(org_id):
    """Source records beside their ledger echoes, for one customer (FinSummary)."""
    from common.schemas.org_aspects import FinSummary
    from datetime import timezone as _tz
    from apps.accounts.services.terms_ledger import customers_cash
    Ledger = dj_apps.get_model('accounts', 'Ledger')
    Invoice = dj_apps.get_model('transactions', 'Invoice')
    cent = Decimal('0.01')
    mismatches = []

    receivable = Decimal('0')
    receivable_ledger = Decimal('0')
    for inv in Invoice.objects.filter(customer_id=org_id):
        balance = Decimal(str((inv.totals or {}).get('balance') or 0))
        echo = Decimal(str(Ledger.objects.filter(invoice_id=inv.pk, model_name='invoice')
                           .aggregate(s=models.Sum('value_available'))['s'] or 0))
        receivable += balance
        receivable_ledger += echo
        if balance.quantize(cent) != echo.quantize(cent):
            mismatches.append(f"invoice {inv.ida or inv.pk}: balance {balance.quantize(cent)}, ledger {echo.quantize(cent)}")

    unapplied = Decimal('0')
    unapplied_ledger = Decimal('0')
    # Payments received less payments made to them, not applied to anything: available carries the sign
    # (Bill, 2026-12-20: "Payments can be negative, that we paid them money that is not in balance
    # with their account"). Money out was left out.
    for cash in customers_cash(org_id):
        # The same invariant on the AR side. This one already compared available to a
        # ledger echo; the echo can be wrong in the same direction, the invariant cannot.
        out_of_range = _cash_outside_its_own_range(cash)
        if out_of_range:
            mismatches.append(out_of_range)
        available = Decimal(str(cash.available or 0))
        echo = -Decimal(str(Ledger.objects.filter(model_name='cash', parent_id=cash.pk)
                            .aggregate(s=models.Sum('value_available'))['s'] or 0))
        unapplied += available
        unapplied_ledger += echo
        if available.quantize(cent) != echo.quantize(cent):
            mismatches.append(f"cash {cash.ida or cash.pk}: available {available.quantize(cent)}, ledger {echo.quantize(cent)}")

    return FinSummary(
        receivable=float(receivable), receivable_ledger=float(receivable_ledger),
        unapplied_cash=float(unapplied), unapplied_cash_ledger=float(unapplied_ledger),
        net=float(receivable - unapplied), in_step=not mismatches, mismatches=mismatches[:50],
        dt_computed=datetime.now(_tz.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
    )


#: The stored figures an invoice, receipt or cash moves, by org type: what each save of one brings into
#: step, and what the balance check holds them to (balance_checker.check_stored_balances).
_AGED = ('balances.due', 'balances.current', 'aging.future', 'aging.period_1', 'aging.period_2', 'aging.period_3')
BALANCE_FIGURES = {
    'customer': ('common.net_balance', *(f'customer.{f}' for f in _AGED), 'customer.deposits.unapplied',
                 'summary.receivable', 'summary.receivable_ledger', 'summary.unapplied_cash',
                 'summary.unapplied_cash_ledger', 'summary.net'),
    'vendor': ('common.net_balance', *(f'vendor.{f}' for f in _AGED), 'summary.payable',
               'summary.payable_ledger', 'summary.unapplied_payments', 'summary.net'),
}
#: Every leaf of org.financial update_org_balances writes. Any other leaf (a credit limit, a hold, a
#: scorecard) is someone else's, and stays as it is stored.
OWNED_FIGURES = {
    'customer': (*BALANCE_FIGURES['customer'], 'summary', 'customer.credit.available', 'customer.credit.used',
                 'customer.credit.high', 'customer.balances.open_orders', 'customer.balances.total_exposure',
                 'customer.cash.days_avg_paid', 'customer.cash.invoices_settled',
                 *(f'customer.sales.{f}' for f in ('mtd', 'ytd', 'last_year', 'lifetime', 'dt_last_sale',
                                                   'last_sale_amount')),
                 *(f'customer.margin.{f}' for f in ('mtd', 'ytd', 'last_year', 'pct'))),
    'vendor': (*BALANCE_FIGURES['vendor'], 'summary', 'vendor.credit.available', 'vendor.credit.used',
               *(f'vendor.purchases.{f}' for f in ('mtd', 'ytd', 'last_year', 'lifetime', 'dt_last_purchase',
                                                   'last_purchase_amount'))),
}


def figure(financial: Optional[dict], path: str):
    """The leaf of a stored financial at a dotted path; None when it is not there."""
    value = financial
    for key in path.split('.'):
        value = value.get(key) if isinstance(value, dict) else None
    return value


def _with_figures(stored: Optional[dict], worked_out: dict, paths) -> dict:
    """The stored financial with these figures put in their places: nothing else in it changes, except
    that a leaf the schema declares and the record lacks is filled with its default."""
    from apps.orgs.models.constants import _deep_merge_dict
    out = _deep_merge_dict(worked_out, stored or {})
    for path in paths:
        *parents, leaf = path.split('.')
        node = out
        for key in parents:
            node = node[key]
        node[leaf] = figure(worked_out, path)
    return out


def _read_financial(org):
    """org.financial through its schema, the only shape it may take."""
    from common.schemas.org_aspects import OrgFinancial
    try:
        return OrgFinancial.model_validate(org.financial or {})
    except PydanticValidationError as e:
        raise _unreadable_financial(org, e) from e


def work_out_balances(org, as_of_date: Optional[date] = None):
    """The org's financial (OrgFinancial) with its BALANCE_FIGURES worked out from its records, aged to
    the date (today). Nothing is written. The refresh and the balance check both read this one answer."""
    fin = _read_financial(org)
    buckets = open_documents_aging(org.pk, org.org_type, as_of_date)
    fin.common.net_balance = float(buckets['total'])
    if org.org_type in ('customer', 'vendor'):
        store_aging(getattr(fin, org.org_type), buckets)
    if org.org_type == 'customer':
        # Unapplied cash on account: the summary's figure, not a second sum of it.
        # WC2: $oCust.balanceAvailableCashEntries := ds.Cash.query("amountAvailable # 0 & ida_customer").sum(amountAvailable)
        fin.summary = compute_org_summary(org.pk)
        fin.customer.deposits.unapplied = fin.summary.unapplied_cash
        fin.common.net_balance = fin.summary.net
    elif org.org_type == 'vendor':
        fin.summary = compute_vendor_summary(org.pk)
        fin.common.net_balance = -fin.summary.net          # we owe: negative to us
    return fin


def lock_orgs(org_ids) -> list:
    """Hold these orgs' rows until the transaction ends, taken in id order, so two saves cannot each
    wait on the other. Documents and cash are locked before orgs. ``no_key``: a document being inserted
    for the org only checks that it exists, and does not wait."""
    OrgBase = dj_apps.get_model('orgs', 'OrgBase')
    return list(OrgBase.objects.select_for_update(no_key=True, of=('self',))
                .filter(pk__in=set(org_ids) - {None}).order_by('pk'))


def update_org_balances(org: 'OrgBase', save: bool = True) -> Dict[str, Any]:
    """
    Update an org's financial.balances and financial.aging fields based on ledger records.
    
    AUDIT: This is the REAL-TIME balance update, called after every invoice/cash save.
    Changes take effect immediately and affect credit decisions.
    
    WHAT THIS UPDATES:
    1. org.financial[org_type].balances.due      - Total amount owed
    2. org.financial[org_type].balances.current  - Amount not yet past due
    3. org.financial[org_type].aging.future      - Amount due more than 30 days out
    4. org.financial[org_type].aging.period_1/2/3 - Past due buckets
    5. org.financial[org_type].credit.available  - Credit limit minus balance due
    6. org.financial[org_type].credit.used       - Current credit utilization
    7. customer only: deposits.unapplied, credit.high, balances.open_orders,
       balances.total_exposure, cash.days_avg_paid, cash.invoices_settled
    8. org.financial.common.net_balance

    The shape is common.schemas.org_aspects.OrgFinancial. Any failure raises —
    a credit figure that silently becomes 0 approves credit it should refuse.
    
    FINANCIAL IMPACT:
    - Credit available directly affects whether new orders are blocked
    - Aging data drives collection efforts and customer hold decisions
    - Balance due appears on statements and affects cash terms
    
    AUDIT TRAIL:
    - This function does NOT create ledger records (that's on_invoice_save)
    - It only READS ledgers and WRITES to org.financial JSON
    - Only the figures worked out here are written (OWNED_FIGURES, _store_figures), never the whole
      org: a customer whose default ship_via left the list still has the right balance

    TWO SAVES AT ONCE: when it saves, the org's row is locked first and the ledger summed after, so
    the second of two saves waits, then counts the first one's rows. The financial and metrics worked
    from are the locked row's, never the caller's copy: a credit limit changed since the caller read
    the org stands.
    
    Args:
        org: The org instance to update
        save: Whether to save the org after updating (default True)
    
    Returns:
        The updated financial dict (for inspection/logging)
    """
    if not save:
        return _work_out_figures(org)
    with transaction.atomic():
        locked = lock_orgs([org.pk])
        if not locked:
            raise type(org).DoesNotExist(f'org {org.pk} is gone: its balances cannot be stored')
        org.financial, org.metrics = locked[0].financial, locked[0].metrics
        _work_out_figures(org)
        _store_figures(org, ('financial', 'metrics') if org.org_type == 'customer' else ('financial',))
    return org.financial


def _work_out_figures(org) -> Dict[str, Any]:
    """Every figure of OWNED_FIGURES, worked out and set on the org in memory (and a customer's metrics)."""
    org_id, org_type = org.pk, org.org_type
    # AUDIT: Recalculate from source ledger records (single source of truth)
    # This ensures displayed balances always match actual ledger state
    fin = work_out_balances(org)

    if org_type in ('customer', 'vendor'):
        role = getattr(fin, org_type)
        total = role.balances.due
        if role.credit.limit:
            role.credit.available = max(0.0, role.credit.limit - total)
            role.credit.used = total

    if org_type == 'customer':
        # --- Credit decision metrics (from WC2 mining) ---
        cust = fin.customer

        # High credit: peak balance ever reached.
        cust.credit.high = max(cust.credit.high, total)

        # Open orders exposure.
        Order = dj_apps.get_model('transactions', 'Order')
        from common.json_lookups import totals_total
        cust.balances.open_orders = float(Order.objects.filter(
            customer_id=org_id,
            status__in=['planned', 'released', 'in-progress'],
        ).annotate(_total=totals_total()).aggregate(total=models.Sum('_total'))['total'] or Decimal('0'))
        cust.balances.total_exposure = total + cust.balances.open_orders - cust.deposits.unapplied

        # Days average paid — one helper, shared with org_metrics, which held a second
        # copy of this broken the same way (both read Ledger.dt_applied, which nothing set).
        from apps.accounts.services.terms_ledger import settlement_days
        days = settlement_days(org_id, 'invoice')
        cust.cash.days_avg_paid = round(sum(days) / len(days)) if days else 0
        cust.cash.invoices_settled = len(days)

    if org_type == 'customer':
        from apps.orgs.services.org_metrics import compute_org_metrics
        org.metrics = compute_org_metrics(org)
        # The sales slots of financial are views of the metrics (one source).
        p = org.metrics['periods']
        cust = fin.customer
        cust.sales.mtd, cust.sales.ytd, cust.sales.lifetime = p['mtd']['amount'], p['ytd']['amount'], p['lifetime']['amount']
        cust.margin.mtd, cust.margin.ytd = p['mtd']['margin'], p['ytd']['margin']
        cust.margin.pct = round(p['ytd']['margin'] / p['ytd']['amount'] * 100, 2) if p['ytd']['amount'] else 0.0
        # Sales and margin by period, from the invoices (never typed, never imported only).
        Invoice = dj_apps.get_model('transactions', 'Invoice')
        periods, last = compute_period_totals(
            Invoice.objects.filter(customer_id=org_id))
        for key, target in (('amount', fin.customer.sales), ('margin', fin.customer.margin)):
            for p in ('mtd', 'ytd', 'last_year'):
                setattr(target, p, float(periods[key][p]))
        fin.customer.sales.lifetime = float(periods['amount']['lifetime'])
        ytd_sales = periods['amount']['ytd']
        fin.customer.margin.pct = float((periods['margin']['ytd'] / ytd_sales * 100).quantize(Decimal('0.01'))) if ytd_sales else 0.0
        # No invoice left: no last sale. A deleted invoice's figures do not stay behind.
        fin.customer.sales.dt_last_sale, fin.customer.sales.last_sale_amount = (
            (last[0], float(last[1])) if last else (None, 0.0))
    elif org_type == 'vendor':
        Purchase = dj_apps.get_model('transactions', 'Purchase')
        periods, last = compute_period_totals(
            Purchase.objects.filter(vendor_id=org_id),
            keys=('amount',))
        for p in ('mtd', 'ytd', 'last_year', 'lifetime'):
            setattr(fin.vendor.purchases, p, float(periods['amount'][p]))
        fin.vendor.purchases.dt_last_purchase, fin.vendor.purchases.last_purchase_amount = (
            (last[0], float(last[1])) if last else (None, 0.0))

    org.financial = _with_figures(org.financial, fin.model_dump(),
                                  OWNED_FIGURES.get(org_type, ('common.net_balance',)))
    return org.financial


def _store_figures(org: 'OrgBase', fields) -> None:
    """Write figures the server worked out on an org, and those alone, as every other computed
    figure is written (an item's buckets, a line's totals, a vendor's scorecard): a queryset
    update. org.save judges the whole record, and refused a balance over an unrelated field. The
    caller holds the org's row, and these fields are that row's with the figures put in. The
    version moves on, so a form opened before this cannot save the old figures back."""
    from apps.orgs.models import OrgBase
    row = OrgBase.objects.filter(pk=org.pk)
    org.dt_modified = int(timezone.now().timestamp() * 1000)
    row.update(**{f: getattr(org, f) for f in fields}, dt_modified=org.dt_modified,
               version=models.F('version') + 1)
    org.version = row.values_list('version', flat=True).get()


def _unreadable_financial(org, error) -> Refused:
    """The org's stored financial does not fit its schema, so no balance can be worked out from it."""
    fields = [f"financial.{'.'.join(map(str, e['loc']))}" for e in error.errors()]
    wrong = '; '.join(f"{name}: {e['msg']}" for name, e in zip(fields, error.errors()))
    return Refused(409, 'org_financial_unreadable',
                   f"Nothing was changed: the balance of {org.org_type} {org.company or org.pk} cannot be worked "
                   f"out from its own record ({wrong}). Correct it there, then try again.",
                   {'org_id': org.pk, 'fields': fields})


def refresh_org_balances(org_ids) -> None:
    """Bring the stored balances of these orgs into step with their ledgers: every org a document
    touches, the one it was on before this save included. A failure raises, and the save that
    moved the ledger fails with it. In id order, so two saves cannot each wait on the other."""
    with transaction.atomic():
        for org in lock_orgs(org_ids):
            update_org_balances(org)


def _ledger_orgs(model_name: str, record_id) -> set:
    """The orgs a document's own ledger rows are on now."""
    Ledger = dj_apps.get_model('accounts', 'Ledger')
    return set(Ledger.objects.filter(model_name=model_name, parent_id=record_id).values_list('org_id', flat=True))


def _cash_rows_follow_the_invoice(invoice) -> set:
    """Cash that names no customer is on its invoice's customer's account (cash_account_of), so when the
    invoice changes hands its row is made again from the cash. The cash is locked: a save of it at the
    same moment writes the same row. Returns the orgs the rows were on."""
    Cash = dj_apps.get_model('transactions', 'Cash')
    moved = [cash.pk for cash in Cash.objects.filter(invoice_id=invoice.pk, customer_id__isnull=True)
             .select_related('invoice') if cash_row_orgs(cash) != _ledger_orgs('cash', cash.pk)]
    before = set()
    for cash in Cash.objects.select_for_update(of=('self',)).filter(pk__in=moved).order_by('pk'):
        before |= write_cash_ledger(cash)
    return before


def cash_row_orgs(cash) -> set:
    """The org a cash's ledger row belongs on, as a set: empty when it is on nobody's account."""
    from .terms_ledger import cash_account_of
    account = cash_account_of(cash, cash.invoice)
    return {account[1]} if account else set()


@contextmanager
def _ledger_written(document):
    """A ledger that cannot be written for a reason its writer names (terms that do not exist) refuses
    the save and says so. Any other failure is a fault and raises as itself."""
    try:
        yield
    except ValueError as e:
        name = f"{document._meta.model_name} {getattr(document, 'ida', None) or document.pk}"
        raise Refused(409, 'ledger_not_written',
                      f"Nothing was changed: the ledger of {name} cannot be written. {e} Correct it, then try "
                      f"again.") from e


def _stamp_ledger_metadata(invoice, ledger_records, dt_sync: int) -> None:
    """
    Stamp invoice.metadata.ledger with the current ledger state.

    AUDIT: This creates a self-diagnosing fingerprint on the invoice so any
    reader can tell whether ledger records are in sync without querying the
    Pending table.

    DATA STRUCTURE (invoice.metadata["ledger"]):
        {
            "entries": [
                {"ledger_id": 42, "value_original": 500.0,
                 "value_available": 500.0, "dt_due": <epoch_ms>},
                ...
            ],
            "total_original": 1000.0,
            "dt_sync": <epoch_ms>   # when the ledger and the org balances were written,
                                     # together. 0 only on a record an older version left.
        }
    """
    entries = []
    total_original = 0.0
    for lr in (ledger_records or []):
        dt_due_ms = 0
        dt_due = getattr(lr, 'dt_due', None)
        if dt_due is not None:
            try:
                dt_due_ms = int(dt_due.timestamp() * 1000)
            except Exception:
                dt_due_ms = 0
        vo = float(getattr(lr, 'value_original', 0) or 0)
        va = float(getattr(lr, 'value_available', 0) or 0)
        entries.append({
            'ledger_id': lr.pk,
            'value_original': vo,
            'value_available': va,
            'dt_due': dt_due_ms,
        })
        total_original += vo

    meta = getattr(invoice, 'metadata', None) or {}
    if not isinstance(meta, dict):
        meta = {}
    meta['ledger'] = {
        'entries': entries,
        'total_original': total_original,
        'dt_sync': dt_sync,
    }
    invoice.metadata = meta
    invoice.save(update_fields=['metadata', 'dt_modified', 'version'])




def _as_decimal_amount(value: object) -> Decimal:
    try:
        return Decimal(str(value or 0))
    except Exception:
        return Decimal('0')


def _stage_invoice_gl_accounts(invoice) -> None:
    defaults = get_invoice_cash_staging_defaults()
    total_val = _as_decimal_amount(((getattr(invoice, 'totals', None) or {}).get('total')))
    if total_val == 0:
        total_val = _as_decimal_amount(getattr(invoice, 'total', 0))

    metadata = getattr(invoice, 'metadata', None) or {}
    if not isinstance(metadata, dict):
        metadata = {}

    metadata['gl_accounts'] = {
        'event': 'invoice-created',
        'postings': [
            {
                'side': 'debit',
                'purpose': 'accounts_receivable',
                'account': defaults.get('accounts_receivable', ''),
                'amount': float(total_val),
            },
            {
                'side': 'credit',
                'purpose': 'sales_revenue',
                'account': defaults.get('sales_revenue', ''),
                'amount': float(total_val),
            },
        ],
    }
    invoice.metadata = metadata
    try:
        now_ms = int(timezone.now().timestamp() * 1000)
        invoice.__class__.objects.filter(pk=invoice.pk).update(metadata=metadata, dt_modified=now_ms)
    except Exception:
        pass


def _stage_cash_gl_accounts(cash) -> None:
    method_name = getattr(cash, 'method', '') or ''
    defaults = get_invoice_cash_staging_defaults(
        cash_method_name=method_name,
        cash_method_metadata=None,
    )
    if cash.dt_journaled:
        return                          # posted: the preview stays what the journal holds
    amount = _as_decimal_amount(getattr(cash, 'amount', 0))
    abs_amount = abs(amount)
    is_received = amount > 0  # positive = money in, negative = money out (refunds, disbursements)

    metadata = getattr(cash, 'metadata', None) or {}
    if not isinstance(metadata, dict):
        metadata = {}

    if amount:
        from apps.accounts.services.journalize import ADJUSTMENT_ROLES, _role, cash_out_accounts
        stage = {'event': 'cash-received' if is_received else 'cash-disbursed', 'postings': []}
        try:
            if is_received:
                method = method_name.lower()
                debit, purpose = ((_role(ADJUSTMENT_ROLES[method]), method) if method in ADJUSTMENT_ROLES
                                  else (defaults.get('cash_receipt', ''), 'cash_receipt'))
                credit, credit_purpose = defaults.get('accounts_receivable', ''), 'accounts_receivable'
            else:
                debit, purpose, credit = cash_out_accounts(cash)
                credit_purpose = 'cash_disbursement'
            stage['postings'] = [
                {'side': 'debit', 'purpose': purpose, 'account': debit, 'amount': float(abs_amount)},
                {'side': 'credit', 'purpose': credit_purpose, 'account': credit, 'amount': float(abs_amount)},
            ]
        except (ValueError, ValidationError) as e:      # it cannot post as it stands: say why
            stage['error'] = '; '.join(e.messages) if isinstance(e, ValidationError) else str(e)
        metadata['gl_accounts'] = stage
    else:
        metadata.pop('gl_accounts', None)               # no money, no entry

    cash.metadata = metadata
    try:
        now_ms = int(timezone.now().timestamp() * 1000)
        cash.__class__.objects.filter(pk=cash.pk).update(metadata=metadata, dt_modified=now_ms)
    except Exception:
        pass


def reverse_gl_entries(instance, reason: str = '', event_id: str | None = None,
                       accounts=None) -> int:
    """Create contra entries that reverse the standing GL postings for an instance.

    ``event_id`` narrows it to one event's rows (a workorder line event, an inventory
    movement), leaving the record's other events standing; ``accounts`` narrows it to the rows
    on those accounts (a restatement that corrects one part of a posting, e.g. its COGS).

    USER-INITIATED ACTION — called when a journalized record needs correction.
    The original entries stay as permanent record; reversal creates mirror
    entries (debit↔credit swapped, same amounts). Standard double-entry
    accounting: no erasure, only reversal.

    It writes no mark on the record: the unjournalize command clears dt_journaled.

    Returns the number of reversal GlJournal records created.
    """
    created = reverse_gl_rows(instance._meta.model_name, instance.pk, event_id=event_id, accounts=accounts)
    if created:
        instance.refresh_from_db(fields=['comments'])     # a reversal dated in a later month noted it there

    # A GL function reverses GL; it never writes a mark on the source. The unjournalize
    # command clears dt_journaled (invoice 1050-inv was left journalized with its lock
    # cleared here: Fable review H11, 2026-09-28).

    return created


def reverse_gl_rows(source_model: str, source_id: int, *, event_id: str | None = None, accounts=None,
                    source: str = 'automation', note: str = '') -> int:
    """The one place GL rows are reversed: the mirror of each standing row of this source, naming the row it
    reverses. A record's entry (reverse_gl_entries) and a manual one (manual_entry) both come here. Returns how many."""
    GlJournal = dj_apps.get_model('accounts', 'GlJournal')

    originals = GlJournal.objects.filter(
        source_id=source_id,
        source_model=source_model,
    ).order_by('id')
    if event_id is not None:
        originals = originals.filter(event_id=event_id)
    if accounts is not None:
        originals = originals.filter(account__in=list(accounts))

    # Reverse only what is still standing: a row is standing until a reversal names it
    # (reversal_of). A record can be posted, reversed, posted again and reversed again
    # (Bite 2 #4); counting reversals by position could not tell two events apart (Fable H1).
    reversal_model = f'{source_model}_reversal'
    reversed_ids = set(GlJournal.objects.filter(reversal_of__in=originals.values('id'))
                       .values_list('reversal_of', flat=True))
    standing = [row for row in originals if row.pk not in reversed_ids]
    if not standing:
        return 0  # nothing posted, or everything posted is already reversed

    from apps.accounts.services.gl_posting import post
    return len(post([
        dict(                         # Swap debit↔credit
            # The same document reference as the line it reverses: the pair reads together,
            # told apart by side and source_model. Unset, the ida fell back to the row id.
            ida=orig.ida,
            account=orig.account,
            debit=orig.credit,    # original credit becomes reversal debit
            credit=orig.debit,    # original debit becomes reversal credit
            source=source,
            type=orig.type,
            note=note,
            source_id=source_id,
            source_model=reversal_model,
            event_id=orig.event_id,
            reversal_of=orig.pk,
            dt_document=orig.dt_document,         # the period of the row it takes back, while it is open
        ) for orig in standing], mends=standing))


def _record_ledger_sync(invoice, ledger_records) -> None:
    """Write the Pending that says this invoice's ledger was rebuilt, already processed: the ledger, the
    org balances and this record are one transaction, so none is ever committed open. One an older
    version left open is closed too: this rebuild is what it asked for."""
    from apps.core.models import Pending

    inv_ida = invoice.ida or str(invoice.pk)
    for left_open in Pending.objects.filter(purpose=LEDGER_SYNC_PURPOSE, record_id=str(invoice.pk), dt_processed=0):
        left_open.mark_processed()
    Pending.objects.create(
        model_name='invoice',
        record_id=str(invoice.pk),
        purpose=LEDGER_SYNC_PURPOSE,
        name=f'Ledger Sync: Invoice {inv_ida}'[:120],
        dt_processed=int(timezone.now().timestamp() * 1000),
        config={
            'invoice_id': invoice.pk,
            'invoice_ida': inv_ida,
            'org_id': invoice.customer_id,
            'ledger_ids': [lr.pk for lr in (ledger_records or [])],
            'total_original': sum(float(lr.value_original or 0) for lr in (ledger_records or [])),
            'reason': 'invoice-save',
        },
    )


def rebuild_invoice_ledger(invoice) -> None:
    """An invoice's ledger echoes what it reads — total, terms, customer (Bill, 2026-09-24:
    rebuild when any of them changes, not the total alone). Inside a save it is marked and
    done once at the flush, however many of them changed; outside one, now."""
    from apps.core.services import unit_of_work as uow
    key = ('ledger', 'invoice', invoice.pk)
    if not uow.defer(key, lambda: on_invoice_save(invoice, replace_ledgers=True)):
        on_invoice_save(invoice, replace_ledgers=True)


@transaction.atomic      # the ledger, the balances and the Pending, or none of them
def on_invoice_save(invoice, replace_ledgers: bool = True) -> None:
    """
    Handle invoice save: create ledger records and update org balances, whole or not at all.

    AUDIT: This is the PRIMARY entry point for invoice-related ledger creation.
    Called via signal or directly after invoice.save().

    PIPELINE:
    1. Create/replace Ledger records based on cash terms
       and move the ledger row of its cash that names no customer (_cash_rows_follow_the_invoice)
    2. Update the balances of the invoice's customer, and of the customer its rows were on before
    3. Stamp ``invoice.metadata.ledger`` with the entries and the time
    4. Record it: a processed Pending (``purpose='ledger-sync'``)
    A failure at any step raises: the invoice's save fails with it, and says what to correct.

    FINANCIAL IMPACT:
    - New invoice increases org balance_due
    - Credit available decreases (potentially triggering holds)
    - Aging buckets shift based on due dates

    AUDIT TRAIL:
    - Each ledger has parent_id pointing to invoice.id
    - Each ledger has model_name='invoice' for type identification
    - value_original captures initial amount (immutable)
    - value_available tracks current unpaid balance (mutable via cash)
    - invoice.metadata.ledger records what the invoice thinks the ledger holds

    Args:
        invoice: The saved Invoice instance
        replace_ledgers: Whether to delete existing ledgers first (default True)
                        Set False only during batch rebuild operations
    """
    from .terms_ledger import apply_terms_for_invoice

    _stage_invoice_gl_accounts(invoice)

    before = _ledger_orgs('invoice', invoice.pk)
    with _ledger_written(invoice):
        ledger_records = apply_terms_for_invoice(invoice, replace=replace_ledgers)
        before |= _cash_rows_follow_the_invoice(invoice)
    refresh_org_balances({invoice.customer_id, *before})
    _stamp_ledger_metadata(invoice, ledger_records, dt_sync=int(timezone.now().timestamp() * 1000))
    _record_ledger_sync(invoice, ledger_records)


@transaction.atomic      # the ledger and the balances, or neither
def on_cash_save(cash) -> None:
    """
    Handle cash save: create cash ledger and update org balances.
    
    AUDIT: This is the PRIMARY entry point for cash-related ledger creation.
    Called via signal or directly after cash.save().
    
    WHAT HAPPENS:
    1. DELETE any existing ledger records for this cash (idempotent)
    2. Create its ledger record: minus what is available, so cash paid out to a customer is positive
    3. Update org balances to reflect cash receipt
    
    LEDGER VALUE CONVENTION:
    - Invoice ledgers: POSITIVE value (money owed TO company)
    - Cash ledgers: NEGATIVE value (money received FROM customer), positive for money paid TO them
    - Balance = Sum of all ledgers = Invoices - Cash
    
    FINANCIAL IMPACT:
    - Cash decreases org balance_due
    - Credit available increases (may release holds)
    - May shift items out of aging buckets (depending on application)
    
    AUDIT TRAIL:
    - Cash ledger has parent_id pointing to cash.id
    - Cash ledger has model_name='cash' for type identification
    - Negative values in value_original and value_available
    - Links to invoice via invoice_id FK
    
    Args:
        cash: The saved Cash instance
    """
    _stage_cash_gl_accounts(cash)

    with _ledger_written(cash):
        before = write_cash_ledger(cash)

    # Update org balances: the cash's own customer, else its invoice's customer; its vendor; and the
    # org its row was on before this save.
    invoice = getattr(cash, 'invoice', None)
    refresh_org_balances({cash.customer_id or getattr(invoice, 'customer_id', None), cash.vendor_id, *before})


def write_cash_ledger(cash) -> set:
    """A cash's ledger row, made again from the cash: whole, or left as it was. Returns the orgs its
    rows were on."""
    from .terms_ledger import cash_date, record_cash
    Ledger = dj_apps.get_model('accounts', 'Ledger')

    # Both or neither: a rebuild that fails leaves the rows as they were.
    with transaction.atomic():
        before = _ledger_orgs('cash', cash.id)
        Ledger.objects.filter(model_name='cash', parent_id=cash.id).delete()

        # AUDIT: Cash ledger value = −available (unapplied), original = −amount.
        # WC2: aLdgValue{1} := -ent.amountAvailable; aLdgOrig{1} := -ent.amount
        # Kept at 0 when fully applied — the invoice ledgers carry what was paid.
        # Cash paid out to a customer is negative, so its row is positive: it raises what they owe.
        record_cash(invoice=cash.invoice, amount=Decimal(str(cash.available or 0)),
                    dt_paid=cash_date(cash), cash=cash)
    return before


@transaction.atomic      # the ledger and the balances, or neither
def on_receipt_save(receipt) -> None:
    """A payable's ledger echoes the payable (Bill: AP works just as AR does).

    The vendor's claim (vendor_invoice_amount) is reconciled against what we recorded,
    never used as the total: a difference is flagged on the receipt, the way the ledger
    echo is flagged on the org. It catches overbilling, freight added later and short
    shipments — the check a payables clerk does by hand.
    """
    from .terms_ledger import apply_terms_for_payable
    before = _ledger_orgs('receipt', receipt.pk)
    with _ledger_written(receipt):
        apply_terms_for_payable(receipt, replace=True)
    _flag_vendor_claim(receipt)
    refresh_org_balances({receipt.vendor_id, *before})


def _flag_vendor_claim(receipt) -> None:
    """metadata.vendor_claim: what the vendor billed, what we recorded, and whether they agree."""
    claimed = Decimal(str(getattr(receipt, 'vendor_invoice_amount', 0) or 0))
    recorded = Decimal(str((getattr(receipt, 'totals', None) or {}).get('total') or 0))
    if not claimed and not recorded:
        return
    cent = Decimal('0.01')
    flag = {
        'claimed': float(claimed), 'recorded': float(recorded),
        'difference': float((claimed - recorded).quantize(cent)),
        'in_step': claimed.quantize(cent) == recorded.quantize(cent),
    }
    meta = receipt.metadata if isinstance(getattr(receipt, 'metadata', None), dict) else {}
    if meta.get('vendor_claim') == flag:
        return
    meta = {**meta, 'vendor_claim': flag}
    receipt.__class__.objects.filter(pk=receipt.pk).update(metadata=meta)


def rebuild_org_ledgers(org: 'OrgBase') -> Dict[str, int]:
    """
    Rebuild all ledger records for an org from source documents.
    
    AUDIT: This is a DATA REPAIR function. Use with extreme caution!
    
    ⚠️  WARNING: DESTRUCTIVE OPERATION ⚠️
    This function DELETES all existing ledger records for an org and
    recreates them from source invoices and cash_entries. This should only
    be used when ledger data is known to be corrupted.
    
    WHEN TO USE:
    - balance_checker.check_cash shows persistent discrepancies that can't be explained
    - After data migration or import where ledgers weren't created
    - When cash applications have become out of sync
    
    WHEN NOT TO USE:
    - For routine maintenance (use balance_checker.check_cash / update_org_balances instead)
    - If you don't understand why ledgers are out of balance
    - In production without a backup
    
    WHAT HAPPENS:
    1. ATOMIC TRANSACTION BEGINS (all or nothing)
    2. DELETE all ledger records for this org
    3. For each invoice: recreate ledger(s) based on cash terms
    4. For each cash entry: recreate negative ledger record
    5. Update org.financial balances
    6. COMMIT TRANSACTION
    
    AUDIT TRAIL:
    - New ledgers will have fresh created timestamps
    - Any cash application history is reconstructed, not preserved
    - Returns counts for verification
    
    Args:
        org: The org to rebuild ledgers for
    
    Returns:
        Dict with operation counts:
        - deleted: Number of ledger records deleted
        - invoice_ledgers: Number of invoice ledgers created
        - cash_ledgers: Number of cash ledgers created
    """
    from .terms_ledger import apply_terms_for_invoice, apply_terms_for_payable
    
    Ledger = dj_apps.get_model('accounts', 'Ledger')
    Invoice = dj_apps.get_model('transactions', 'Invoice')
    Cash = dj_apps.get_model('transactions', 'Cash')
    
    org_id = getattr(org, 'id', None)
    
    # AUDIT: Wrap entire operation in atomic transaction
    # If any step fails, all changes are rolled back
    with transaction.atomic():
        # =======================================================================
        # STEP 1: Delete all existing ledgers for this org
        # AUDIT: This is the destructive step - no going back after commit
        # =======================================================================
        deleted_count = Ledger.objects.filter(
            org_id=org_id
        ).delete()[0]
        
        counts = {
            'deleted': deleted_count,
            'invoice_ledgers': 0,
            'receipt_ledgers': 0,
            'cash_ledgers': 0,
        }
        
        # =======================================================================
        # STEP 2: Recreate invoice ledgers from source documents
        # =======================================================================
        invoices = Invoice.objects.filter(customer_id=org_id)
        for invoice in invoices:
            ledgers = apply_terms_for_invoice(invoice, replace=False)
            counts['invoice_ledgers'] += len(ledgers)
        
        # =======================================================================
        # STEP 3: Recreate cash ledgers from source documents  
        # =======================================================================
        # A vendor's bills and prepayments are its rows too (2026-12-20: they were deleted and
        # not made again, and so was a customer's cash that names no invoice).
        for receipt in dj_apps.get_model('transactions', 'Receipt').objects.filter(vendor_id=org_id):
            counts['receipt_ledgers'] += len(apply_terms_for_payable(receipt))
        for cash in Cash.objects.filter(models.Q(customer_id=org_id) | models.Q(vendor_id=org_id)
                                        | models.Q(customer_id__isnull=True, invoice__customer_id=org_id)):
            write_cash_ledger(cash)
            counts['cash_ledgers'] += Ledger.objects.filter(model_name='cash', parent_id=cash.pk).count()
        
        # =======================================================================
        # STEP 4: Recalculate org balances from fresh ledger data
        # =======================================================================
        update_org_balances(org)
    
    # AUDIT: Log counts for verification
    # invoice_ledgers + cash_ledgers should roughly match deleted count
    # (may differ if terms changed or invoices were added/removed)
    return counts
