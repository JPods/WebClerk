"""Cash pending service for Receipts — AP mirror of cash_pending.py.

Every AP cash application flows through a Pending record with
purpose='cash-application-receipt'. Same Pending model, different purpose.

If the receipt is not locked (dt_journaled == 0), applies immediately.
If locked, stays queued for celery.

changes JSON schema:
    {
        "cash_id": int,
        "receipt_id": int,
        "amount": float,
        "reason": str,
        "contact_id": int|null,
        "state": "pending"|"applied"|"canceled",
        "dt_applied": str|null,
    }
"""
from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any, Dict, Optional

from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

from apps.core.models.pending import RECEIPT_CASH_PURPOSE


def _d(value) -> Decimal:
    return Decimal(str(value or 0))


def _applied(**match) -> Decimal:
    """Σ of the applications that match — the AP mirror of cash_pending._applied.

    AP used to increment the stored total (``paid + amount``) and decrement
    ``cash.available``. Two ways to compute one number, and a retry double-counted. The
    applications are the record; paid and available are read from them (Bill, 2026-09-20).
    """
    from django.db.models import DecimalField, Sum
    from django.db.models.fields.json import KeyTextTransform
    from django.db.models.functions import Cast

    from apps.core.models.pending import Pending

    filters = {f'changes__{k}': v for k, v in match.items()}
    total = (
        Pending.objects.filter(purpose=RECEIPT_CASH_PURPOSE, changes__state='applied', **filters)
        .annotate(amt=Cast(KeyTextTransform('amount', 'changes'),
                           DecimalField(max_digits=14, decimal_places=2)))
        .aggregate(s=Sum('amt'))['s']
    )
    return _d(total)


def _committed(**match) -> Decimal:
    """Applied plus queued — the AP mirror of ``cash_pending._committed``."""
    from apps.core.models.pending import Pending

    filters = {f'changes__{k}': v for k, v in match.items()}
    queued = Decimal('0')
    for p in Pending.objects.filter(purpose=RECEIPT_CASH_PURPOSE, dt_processed=0,
                                    changes__state='pending', **filters):
        queued += _d((p.changes or {}).get('amount'))
    return _applied(**match) + queued


def refresh_receipt_paid(receipt) -> Dict[str, Any]:
    """Recompute the payable's paid and balance from its applications."""
    from apps.accounts.services.terms_ledger import allocate_paid
    from apps.transactions.services.pricing.totals_compute import update_paid

    result = update_paid(receipt, _applied(receipt_id=receipt.pk))
    allocate_paid(receipt)
    return result


@transaction.atomic
def _check_receipt_application(cash, receipt, amount: Decimal) -> None:
    """AP's call into the one application check (``cash_pending._check_application``).

    An application carries its document's sign: a +100 payable takes +60 even though the
    payment out that settles it is -60. That was never the defect — ``refresh_cash_available``
    subtracted AP applications from a negative amount, so a 60.00 payment reported 120.00
    spent after paying 60.00 of it.

    What AP genuinely lacked was any check at all beyond "amount must be positive": no bound
    against the receipt, none against the cash, and no party check. Both sides spend the same
    cash; the one check counts both, in the cash's direction (AR − AP). The party is the
    vendor: a vendor's payment does not pay another vendor's bill.
    """
    from apps.transactions.services.cash.cash_pending import _check_application

    # Posted as an expense, its cost is in the books; the bill's own entry would bring it again
    # (Bill, 2026-12-20, Q420). Taking an application back (a negative amount) is not refused.
    from apps.accounts.services.journalize import expense_postings
    if amount > 0 and expense_postings([cash.pk]).exists():
        raise ValueError(
            f"it is already posted as an expense, so paying {receipt.ida or receipt.pk} with it would count "
            f"the cost twice. Ask an admin to unjournalize it, mark it as a prepayment (category), then "
            f"apply it.")

    # The cash's spend, both sides, is counted inside the one check (B-5).
    # The payee is the vendor, else the receipt's contact: a Small-Sting is owed to the person
    # who filed it (Bill, 2026-10-22), and a payment to someone else does not pay it.
    from apps.accounts.services.small_sting import sting_payment_refusal
    why_not = sting_payment_refusal(receipt)
    if why_not:
        raise ValueError(why_not)
    if receipt.vendor_id:
        party_attr, party_label = 'vendor_id', 'vendor'
    else:
        party_attr, party_label = 'contact_id', 'payee contact'
        if cash.is_prepayment:
            raise ValueError(f"cash {cash.pk} is a prepayment to a vendor and receipt {receipt.pk} is owed to a "
                             f"person. Pay the person named on the receipt.")
        if not cash.contact_id or cash.contact_id != receipt.contact_id:
            raise ValueError(
                f"cannot apply cash {cash.pk} to receipt {receipt.pk}: the receipt is owed to "
                f"contact {receipt.contact_id} and the payment names "
                f"{'contact ' + str(cash.contact_id) if cash.contact_id else 'no contact'}. "
                f"Pay the payee named on the receipt.")
    _check_application(
        cash, receipt, amount,
        target_applied=_committed(receipt_id=receipt.pk),
        party_attr=party_attr, party_label=party_label)


@transaction.atomic                      # locks, checks and writes together, as AR does (Fable L2 H-4)
def apply_cash_to_receipt(
    cash_id: int,
    receipt_id: int,
    amount,
    reason: str = '',
    contact_id: Optional[int] = None,
    acted_by: Optional[int] = None,
) -> Dict[str, Any]:
    """Create a Pending record for AP cash application to a Receipt.

    Mirrors apply_cash_to_invoice, and now actually does: both go through the one
    application check. This said "exactly" while checking only that the amount was
    positive — no bound against the receipt, none against the cash, and no party check.

    The amount is in the receipt's convention: a +100.00 payable takes +60.00 even though
    the cash-out that settles it is -60.00, and ``paid``/``balance`` are derived from those
    applications. A *negative* amount unwinds part of an earlier one — which the old
    "amount must be positive" made impossible to record.

    - If receipt is not locked, applies immediately via Pending.try_apply().
    - If locked (dt_journaled != 0), queues for celery.

    Returns:
        {pending_id, state, amount, applied}
    """
    from apps.core.models.pending import Pending
    from apps.transactions.models import Cash, Receipt

    cash = Cash.objects.select_for_update().get(pk=cash_id)
    receipt = Receipt.objects.select_for_update().get(pk=receipt_id)
    amount = Decimal(str(amount))

    _check_receipt_application(cash, receipt, amount)

    changes = {
        'cash_id': cash_id,
        'receipt_id': receipt_id,
        'amount': float(amount),
        'reason': reason,
        'acted_by': acted_by,
        'contact_id': contact_id,
        'state': 'pending',
        'dt_applied': None,
    }

    # Creating the Pending record triggers try_apply() on save
    pending = Pending.objects.create(
        model_name='cash',
        record_id=str(cash_id),
        name=f'Cash #{cash_id} → Receipt #{receipt_id} ${amount}',
        purpose=RECEIPT_CASH_PURPOSE,
        changes=changes,
    )

    applied = pending.is_processed()

    return {
        'pending_id': pending.pk,
        'state': 'applied' if applied else 'pending',
        'amount': float(amount),
        'applied': applied,
    }


def apply_receipt_cash_pending(pending) -> bool:
    """Apply a single receipt cash Pending record. Called from Pending.try_apply().

    AP mirror of apply_cash_pending(). Returns True on success, False if queued.
    """
    from django.db import OperationalError
    from apps.transactions.models import Cash, Receipt

    changes = pending.changes if isinstance(pending.changes, dict) else {}
    cash_id = changes.get('cash_id')
    receipt_id = changes.get('receipt_id')
    amount_val = changes.get('amount', 0)

    if not cash_id or not receipt_id or not amount_val:
        logger.warning("Pending %s: missing cash_id/receipt_id/amount", pending.pk)
        return False

    amount = Decimal(str(amount_val))

    if pending.is_processed() or (changes or {}).get('state') == 'applied':
        return True                     # already applied — a retry records nothing twice

    try:
        with transaction.atomic():
            try:
                cash = Cash.objects.select_for_update(nowait=True).get(pk=cash_id)
                receipt = Receipt.objects.select_for_update(nowait=True).get(pk=receipt_id)
            except (Cash.DoesNotExist, Receipt.DoesNotExist) as e:
                logger.warning("Pending %s: record not found: %s", pending.pk, e)
                return False

            # A journalized receipt is locked against content edits, not against cash —
            # the same rule AR has always had. paid/balance are derived from applications,
            # so an application changes nothing the GL posted.
            #
            # Rule 10 (Bill, 2026-09-21): a Pending's sole purpose is to apply. The check
            # runs at creation, where a person can still be coached.

            # ── The application is the record; paid and available are read from it ──
            changes['state'] = 'applied'
            changes['dt_applied'] = timezone.now().isoformat()
            pending.changes = changes
            pending.dt_processed = int(timezone.now().timestamp() * 1000)
            pending.save(update_fields=['changes', 'dt_processed', 'dt_modified', 'version'])

            from apps.transactions.services.cash.cash_pending import record_application_event
            record_application_event(receipt, pending, changes, cash)

            refresh_receipt_paid(receipt)    # paid, balance and cash_state; never the status

            # No clamp: paying more than is owed shows as a negative balance for a person
            # to resolve, rather than being quietly absorbed (Axiom 6).
            from apps.transactions.services.cash.cash_pending import (
                note_application, refresh_cash_available)
            refresh_cash_available(cash)
            note_application(pending, 'reversed' if changes.get('reverses') else 'applied',
                             cash, receipt)

            logger.info(
                "Applied receipt cash pending %s: cash %s → receipt %s, $%s (available now $%s)",
                pending.pk, cash.pk, receipt.pk, amount, cash.available,
            )
            return True

    except OperationalError:
        logger.debug("Pending %s: record locked, queued for celery", pending.pk)
        return False


@transaction.atomic
def apply_pending_for_receipt(receipt_id: int) -> Dict[str, Any]:
    """Apply all pending cash records for a receipt after unlock.

    AP mirror of apply_pending_for_invoice.

    Returns:
        {applied_count, still_pending}
    """
    from apps.core.models.pending import Pending
    from apps.transactions.models import Receipt

    receipt = Receipt.objects.select_for_update().get(pk=receipt_id)

    pendings = (
        Pending.objects
        .filter(purpose=RECEIPT_CASH_PURPOSE, dt_processed=0)
        .filter(changes__receipt_id=receipt_id)
        .select_for_update()
        .order_by('dt_created')
    )

    applied_count = 0
    for p in pendings:
        if apply_receipt_cash_pending(p):
            applied_count += 1
            receipt.refresh_from_db()

    still_pending = (
        Pending.objects
        .filter(purpose=RECEIPT_CASH_PURPOSE, dt_processed=0)
        .filter(changes__receipt_id=receipt_id)
        .count()
    )

    return {
        'applied_count': applied_count,
        'still_pending': still_pending,
    }


def get_pending_for_receipt(receipt_id: int) -> Dict[str, Any]:
    """Return all cash pending records for a receipt.

    AP mirror of get_pending_for_invoice.

    Returns:
        {receipt_id, pending: [{id, cash_id, amount, state, reason, dt_created}]}
    """
    from apps.core.models.pending import Pending

    rows = (
        Pending.objects
        .filter(purpose=RECEIPT_CASH_PURPOSE)
        .filter(changes__receipt_id=receipt_id)
        .order_by('-dt_created')
        .values('id', 'changes', 'dt_created', 'dt_processed')
    )

    return {
        'receipt_id': receipt_id,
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
    'apply_cash_to_receipt',
    'apply_receipt_cash_pending',
    'apply_pending_for_receipt',
    'get_pending_for_receipt',
    'RECEIPT_CASH_PURPOSE',
]
