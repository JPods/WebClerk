"""
Erosion Service
===============

Detects and records events where value is lost between transaction stages.

Auto-calculated categories:
  - margin:       Invoice margin < linked quote/order margin
  - discount:     Discount applied at order or invoice stage
  - late-payment: Cash received past due date (carrying cost)

Manual/future categories:
  - fx-loss, return-credit, rework, shipping, bad-debt, price-override, other

Usage:
    from apps.accounts.services.value_erosion import detect_margin_erosion, detect_late_payment

    # Called after invoice save (inside on_invoice_save or Phase 5 of transaction_save)
    events = detect_margin_erosion(invoice)

    # Called after cash save
    events = detect_late_payment(cash)

    # Summaries
    summary = get_org_erosion_summary(org_id, days=90)
"""

import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D, InvalidOperation
from typing import Optional

logger = logging.getLogger(__name__)


def _process_comment(text: str) -> dict:
    """Erosion has no notes field; the explanation is a process comment."""
    from types import SimpleNamespace
    from apps.core.services.comment_stamp import append_comment
    holder = SimpleNamespace(comments={})           # a fresh dict per erosion
    append_comment(holder, 'process', text, source='value_erosion')
    return holder.comments


# ─── Margin Erosion ──────────────────────────────────────────────────

def _same_goods(lines, line_model) -> Optional[tuple]:
    """What the ancestor's lines promised on the goods of these invoice lines, and what the invoice
    made on them: ({amount, margin, discount} promised, the same made, [(invoice line, ancestor line)]).

    Each invoice line is held against the line it was made from, at the invoice line's own quantity: a
    line that ships 4 of 10 is held against four tenths of the ordered line. A line with no line behind it
    was never promised, so it is on neither side. None when no line has one."""
    behind = line_model.objects.in_bulk([source for _, source in lines if source])
    promised, made = ({k: D('0') for k in ('amount', 'margin', 'discount')} for _ in range(2))
    pairs = []
    for line, source in lines:
        ancestor = behind.get(source)
        quantity = _safe_decimal((ancestor.quantity or {}).get('active')) if ancestor else None
        if not quantity:
            continue
        share = (_safe_decimal((line.quantity or {}).get('active')) or D('0')) / quantity
        for key in promised:
            promised[key] += (_safe_decimal((ancestor.totals or {}).get(key)) or D('0')) * share
            made[key] += _safe_decimal((line.totals or {}).get(key)) or D('0')
        pairs.append((line, ancestor))
    return (promised, made, pairs) if pairs else None


def worth_nothing(document) -> bool:
    """The document ended and is not in the GL (ended.py): it lost nothing, because it is worth nothing."""
    from apps.transactions.services import ended
    return ended.is_ended(document) and not getattr(document, 'dt_journaled', 0)


def _remove(records) -> int:
    """Delete what is there, and write nothing where there is nothing: most documents never lost anything."""
    return records.delete()[0] if records.exists() else 0


def remove_automatic(document) -> int:
    """Remove the Erosion records WebClerk worked out from this document's own figures: margin and discount of an
    invoice, discount of an order, the carrying cost and exchange loss of a payment. Called when it ends unjournalized
    or is deleted (ended.give_back; Bill, Q875: "removed"), so a document worth nothing counts in no erosion report.
    A record a person or an agent wrote (is_auto false: a small sting, a note in metadata.erosions) says something that
    happened and is theirs to remove. Returns how many went."""
    from apps.accounts.models import Erosion
    if not document.pk:
        return 0
    return _remove(Erosion.objects.filter(source_model=document._meta.model_name, source_id=document.pk, is_auto=True))


def rebuild_automatic(document) -> None:
    """A document set back from ended has its figures again, and the records worked out from them (ended.take_again):
    an invoice's margin and discount, an order's discount. A payment's carrying cost comes back when a person applies
    it again and it is saved (detect_late_payment), its exchange loss when it is journalized again."""
    kind = document._meta.model_name
    if kind == 'invoice':
        detect_margin_erosion(document)
    if kind in ('invoice', 'order'):
        detect_discount_erosion(document)
    if kind == 'cash':
        detect_late_payment(document)


def detect_margin_erosion(invoice) -> list:
    """
    Compare an invoice's margin with what its order, and its order's quote, promised on the same
    goods: line by line, at the quantity invoiced (_same_goods). An invoice for part of an order has
    lost nothing by leaving the rest to the next one.

    Walks the parent chain: invoice → order → quote.
    Creates an Erosion record for each stage where margin dropped; an earlier save's record of a loss
    that is no longer there is removed.

    Returns list of created Erosion records.
    """
    from apps.accounts.models import Erosion

    results = []
    inv_total = _safe_decimal((getattr(invoice, 'totals', {}) or {}).get('total'))
    if inv_total is None or inv_total <= 0 or worth_nothing(invoice):
        # Nothing is lost on an invoice worth nothing: what an earlier save recorded against its order and quote goes.
        _remove(Erosion.objects.filter(source_model='invoice', source_id=invoice.id, parent_model__in=('order', 'quote'), is_auto=True))
        return results

    lines = [(line, line.parent_line_id) for line in invoice.lines.all()]
    for ancestor in _get_ancestor_chain(invoice):
        anc_model_name = ancestor._meta.model_name
        Erosion.objects.filter(source_model='invoice', source_id=invoice.id, parent_model=anc_model_name,
                               parent_id=ancestor.id, is_auto=True).delete()
        compared = _same_goods(lines, ancestor.lines.model)
        if compared is None:
            break
        promised, made, pairs = compared
        lines = [(line, behind.parent_line_id) for line, behind in pairs]       # the next stage back

        # Positive means we lost value
        margin_loss = (promised['margin'] - made['margin']).quantize(D('0.01'))
        if margin_loss <= 0:
            continue
        pct_loss = D('0')
        if promised['amount'] and made['amount']:
            pct_loss = ((promised['margin'] / promised['amount'] - made['margin'] / made['amount']) * 100).quantize(D('0.01'))
        category = 'discount' if made['discount'] > promised['discount'].quantize(D('0.01')) else 'margin'
        results.append(Erosion.objects.create(
            category=category,
            amount=margin_loss,
            amount_pct=pct_loss / D('100') if pct_loss else None,
            org_id=getattr(invoice, 'customer_id', None),
            contact_id=getattr(invoice, 'contact_id', None),
            source_model='invoice',
            source_id=invoice.id,
            parent_model=anc_model_name,
            parent_id=ancestor.id,
            dt_event=datetime.now(timezone.utc),
            comments=_process_comment(f"Margin dropped ${margin_loss} ({pct_loss}pp) from {anc_model_name} "
                                      f"#{ancestor.id} on the goods invoiced"),
            is_auto=True,
        ))
        logger.info("Erosion detected: invoice %s vs %s %s — $%s margin loss",
                    invoice.id, anc_model_name, ancestor.id, margin_loss)

    return results


# ─── Late Payment Erosion ────────────────────────────────────────────

def detect_late_payment(cash, daily_rate: D = D('0.0005')) -> Optional['Erosion']:
    """
    If cash arrives after ledger due date, record carrying cost as erosion.

    daily_rate: daily cost of capital (default 0.05% = ~18% annual).
    Only fires if there's a ledger record with dt_due < cash date.

    Returns created Erosion record or None.
    """
    from apps.accounts.models import Erosion, Ledger

    if cash.pk and worth_nothing(cash):
        # A payment that ended holds no money, so it was not late: its carrying cost goes (Q875).
        _remove(Erosion.objects.filter(source_model='cash', source_id=cash.id, category='late-payment', is_auto=True))
        return None

    invoice = getattr(cash, 'invoice', None)
    if invoice is None:
        return None

    cash_amount = cash.signed_amount
    if not cash_amount or cash_amount <= 0:
        return None

    from .terms_ledger import cash_date
    dt_paid = cash_date(cash)
    if dt_paid is None:
        return None
    if not dt_paid.tzinfo:
        dt_paid = dt_paid.replace(tzinfo=timezone.utc)

    # Find the earliest unpaid ledger due date for this invoice
    earliest_ledger = (
        Ledger.objects
        # Unpaid means value_available, not dt_applied — which nothing ever set, so the
        # old filter also matched instalments that were fully paid (fixed 2026-09-20).
        .filter(invoice_id=invoice.id, model_name='invoice')
        .exclude(value_available=0)
        .exclude(value_available__isnull=True)
        .order_by('dt_due')
        .first()
    )
    if earliest_ledger is None or earliest_ledger.dt_due is None:
        return None

    dt_due = earliest_ledger.dt_due
    if not dt_due.tzinfo:
        dt_due = dt_due.replace(tzinfo=timezone.utc)

    days_late = (dt_paid - dt_due).days
    if days_late <= 0:
        return None  # Paid on time or early

    carrying_cost = cash_amount * daily_rate * days_late

    # Replace existing auto late-payment erosion for this cash
    Erosion.objects.filter(
        source_model='cash',
        source_id=cash.id,
        category='late-payment',
        is_auto=True,
    ).delete()

    erosion = Erosion.objects.create(
        category='late-payment',
        amount=carrying_cost.quantize(D('0.01')),
        org_id=getattr(invoice, 'customer_id', None),
        contact_id=getattr(invoice, 'contact_id', None),
        source_model='cash',
        source_id=cash.id,
        parent_model='invoice',
        parent_id=invoice.id,
        dt_event=dt_paid,
        comments=_process_comment(f"Cash {days_late} days late on ${cash_amount}. "
              f"Carrying cost at {float(daily_rate * 100):.3f}%/day = ${carrying_cost:.2f}"),
        is_auto=True,
    )

    logger.info(
        "Late cash erosion: cash %s — %d days late, $%s carrying cost",
        cash.id, days_late, carrying_cost,
    )
    return erosion


# ─── Discount Erosion (standalone) ───────────────────────────────────

def detect_discount_erosion(transaction) -> Optional['Erosion']:
    """
    Record erosion when a discount is applied at the transaction level.
    Separate from margin erosion — captures the raw discount amount.

    Only creates a record if totals.discount > 0.
    """
    from apps.accounts.models import Erosion

    totals = getattr(transaction, 'totals', {}) or {}
    discount = _safe_decimal(totals.get('discount', 0))
    total = _safe_decimal(totals.get('total', 0))
    model_name = transaction._meta.model_name

    # Replace existing auto discount erosion for this transaction. With no discount now, or ended, there is none to record.
    _remove(Erosion.objects.filter(
        source_model=model_name,
        source_id=transaction.id,
        category='discount',
        is_auto=True,
    ))
    if not discount or discount <= 0 or worth_nothing(transaction):
        return None

    pct = (discount / (total + discount)) if total and total > 0 else None

    erosion = Erosion.objects.create(
        category='discount',
        amount=discount,
        amount_pct=pct,
        org_id=getattr(transaction, 'customer_id', None),
        contact_id=getattr(transaction, 'contact_id', None),
        source_model=model_name,
        source_id=transaction.id,
        dt_event=datetime.now(timezone.utc),
        comments=_process_comment(f"Discount of ${discount} applied on {model_name} #{transaction.id}"),
        is_auto=True,
    )
    return erosion


# ─── Summary / Reporting ─────────────────────────────────────────────

def get_org_erosion_summary(org_id: int, days: int = 90) -> dict:
    """
    Summarize erosion for an org over the last N days.

    Returns:
        {
            'total': Decimal,
            'by_category': {'margin': Decimal, 'late-payment': Decimal, ...},
            'count': int,
            'period_days': int,
        }
    """
    from apps.accounts.models import Erosion
    from django.db.models import Sum, Count

    cutoff = datetime.now(timezone.utc) - timedelta(days=days)

    qs = Erosion.objects.filter(
        org_id=org_id,
        dt_event__gte=cutoff,
    )

    # Total
    agg = qs.aggregate(
        total=Sum('amount'),
        count=Count('id'),
    )

    # By category
    by_cat_qs = (
        qs.values('category')
        .annotate(cat_total=Sum('amount'))
        .order_by('-cat_total')
    )
    by_category = {row['category']: row['cat_total'] or D('0') for row in by_cat_qs}

    return {
        'total': agg['total'] or D('0'),
        'count': agg['count'] or 0,
        'by_category': by_category,
        'period_days': days,
    }


# ─── Helpers ─────────────────────────────────────────────────────────

def _safe_decimal(val) -> Optional[D]:
    """Convert value to Decimal, returning None on failure."""
    if val is None:
        return None
    try:
        return D(str(val))
    except (InvalidOperation, ValueError, TypeError):
        return None


def _get_ancestor_chain(transaction) -> list:
    """
    Walk parent_id / parent_model chain upward to find ancestor transactions.
    Returns list of ancestor instances (order, quote, etc.) from nearest to farthest.
    """
    from django.apps import apps

    ancestors = []
    current = transaction
    seen = set()  # (model_name, id) tuples for cycle protection

    for _ in range(5):  # Safety limit — chains shouldn't go deeper than 5
        parent_id = getattr(current, 'parent_id', None)
        parent_model = getattr(current, 'parent_model', None)

        if not parent_id or not parent_model:
            break
        key = (parent_model, parent_id)
        if key in seen:
            break  # Cycle protection
        seen.add(key)

        # Resolve parent model class
        try:
            # parent_model is like 'order', 'quote' — need to map to app label
            model_cls = _resolve_transaction_model(parent_model)
            if model_cls is None:
                break
            parent_obj = model_cls.objects.filter(pk=parent_id).first()
            if parent_obj is None:
                break
            ancestors.append(parent_obj)
            current = parent_obj
        except Exception as e:
            logger.warning("Failed to resolve parent %s/%s: %s", parent_model, parent_id, e)
            break

    return ancestors


def sync_metadata_erosions(instance) -> int:
    """
    Persist pending erosion annotations from metadata into Erosion records.

    Scans ``metadata.small_stings[]`` and ``metadata.erosions[]`` for entries
    that have no ``erosion_id`` (or ``erosion_id`` is ``None``).  For each one,
    an Erosion row is created and the resulting ``id`` is written back into the
    metadata entry so subsequent saves skip it.

    Called automatically by the save-view post-save pipeline for every
    BaseModel descendant.

    Returns the number of Erosion records created.
    """
    from apps.accounts.models import Erosion

    metadata = getattr(instance, 'metadata', None)
    if not isinstance(metadata, dict):
        return 0

    model_name = instance._meta.model_name
    instance_id = instance.pk
    if not instance_id:
        return 0

    created_count = 0
    dirty = False

    for list_key in ('small_stings', 'erosions'):
        entries = metadata.get(list_key)
        if not isinstance(entries, list):
            continue

        for entry in entries:
            if not isinstance(entry, dict):
                continue
            # Skip entries already synced
            if entry.get('erosion_id'):
                continue

            category = entry.get('category', 'other')
            amount = _safe_decimal(entry.get('amount', 0))
            if amount is None or amount <= 0:
                continue

            note = entry.get('note', '')
            dt_ms = entry.get('dt')
            dt_event = None
            if dt_ms and isinstance(dt_ms, (int, float)):
                dt_event = datetime.fromtimestamp(dt_ms / 1000, tz=timezone.utc)

            try:
                erosion = Erosion.objects.create(
                    category=category,
                    amount=amount,
                    org_id=getattr(instance, 'customer_id', None) or getattr(instance, 'org_id', None),
                    contact_id=getattr(instance, 'contact_id', None),
                    source_model=model_name,
                    source_id=instance_id,
                    dt_event=dt_event or datetime.now(timezone.utc),
                    comments=_process_comment(note),
                    is_auto=False,
                )
                entry['erosion_id'] = erosion.id
                dirty = True
                created_count += 1
                logger.info(
                    "Metadata erosion synced: %s #%s → Erosion #%s (%s $%s)",
                    model_name, instance_id, erosion.id, category, amount,
                )
            except Exception as exc:
                logger.error(
                    "Failed to create Erosion from metadata entry on %s #%s: %s",
                    model_name, instance_id, exc,
                )

    # Persist the updated metadata with erosion_ids in a single update
    if dirty:
        try:
            type(instance).objects.filter(pk=instance_id).update(metadata=metadata)
            instance.refresh_from_db(fields=['metadata'])
        except Exception as exc:
            logger.error("Failed to write back erosion_ids to metadata: %s", exc)

    return created_count


def _resolve_transaction_model(model_name: str):
    """Map a model_name string to its Django model class."""
    from django.apps import apps

    # All transaction models live in apps.transactions
    MODEL_MAP = {
        'quote': 'transactions.Quote',
        'order': 'transactions.Order',
        'invoice': 'transactions.Invoice',
        'purchase': 'transactions.Purchase',
    }

    dotpath = MODEL_MAP.get(model_name)
    if dotpath:
        app_label, cls_name = dotpath.split('.')
        try:
            return apps.get_model(app_label, cls_name)
        except LookupError:
            return None

    # Fallback: try scanning all models
    for m in apps.get_models():
        if m._meta.model_name == model_name:
            return m
    return None
