"""
Alice Accounting Watchdog — Detect GL imbalances and cash anomalies.

Scans for:
1. GL journal batches where debits != credits
2. Invoices with balance != (total - cash_entries applied)
3. Cash not applied to any invoice
4. Ledger entries with no matching transaction
5. Aging anomalies (past-due invoices with no collection action)
6. Payments posted as an expense whose vendor also has an open receipt or purchase

Creates AliceObservation records for anything out of balance.

Called by: accounting_watchdog_task (Celery, nightly)
"""
from __future__ import annotations

import logging
from decimal import Decimal

from django.db.models import Sum, Q, F, Count
from django.utils import timezone

logger = logging.getLogger('alice.accounting')


def run_accounting_watchdog() -> dict:
    """Run all accounting checks. Returns summary of findings."""
    results = {}
    results['gl_balance'] = check_gl_balance()
    results['invoice_balance'] = check_invoice_balances()
    results['unapplied_cash_entries'] = check_unapplied_cash_entries()
    results['orphan_ledger'] = check_orphan_ledger_entries()
    results['aging'] = check_aging_anomalies()
    results['expense_for_a_bill'] = check_expense_for_a_bill()

    total_obs = sum(r.get('observations', 0) for r in results.values())
    logger.info("Accounting watchdog complete: %d observations created", total_obs)
    return results


def check_gl_balance() -> dict:
    """Check that debits == credits per GL journal batch."""
    from apps.accounts.models import GlJournal

    # Aggregate debits and credits per batch
    batches = (
        GlJournal.objects.filter(batch_id__gt='')
        .values('batch_id')
        .annotate(
            total_debit=Sum('debit'),
            total_credit=Sum('credit'),
            entry_count=Count('id'),
        )
    )

    observations = 0
    imbalanced = []

    for batch in batches:
        debit = Decimal(str(batch['total_debit'] or 0))
        credit = Decimal(str(batch['total_credit'] or 0))
        diff = abs(debit - credit)

        if diff > Decimal('0.01'):  # penny tolerance
            imbalanced.append({
                'batch_id': batch['batch_id'],
                'debit': float(debit),
                'credit': float(credit),
                'diff': float(diff),
                'entries': batch['entry_count'],
            })

            _create_observation(
                category='anomaly',
                model_name='gljournal',
                message=f"GL batch {batch['batch_id']} imbalanced: "
                        f"debits=${debit:.2f} credits=${credit:.2f} diff=${diff:.2f}",
                detail=f"Batch has {batch['entry_count']} entries. "
                       f"Debits and credits must balance within $0.01.",
                dedup_key=f"gl_imbalance_{batch['batch_id']}",
                priority=2,
            )
            observations += 1

    return {
        'batches_checked': batches.count() if hasattr(batches, 'count') else len(list(batches)),
        'imbalanced': len(imbalanced),
        'observations': observations,
        'details': imbalanced[:10],
    }


def check_invoice_balances() -> dict:
    """Check that invoice.balance == invoice.total - sum(cash_entries applied)."""
    from apps.transactions.models import Invoice, Cash

    observations = 0
    mismatches = []

    # Get all non-void invoices with a totals JSON envelope
    from common.json_lookups import totals_total
    invoices = Invoice.objects.exclude(
        status__in=['void', 'canceled', 'draft']
    ).annotate(_total=totals_total()).filter(_total__isnull=False).only('id', 'ida', 'status', 'totals')

    for inv in invoices[:500]:  # batch limit
        # PJPV: read from JSON envelope, not scalar index fields
        totals_env = inv.totals if isinstance(inv.totals, dict) else {}
        if not totals_env:
            import logging
            logging.getLogger(__name__).warning(
                "Invoice %s missing totals JSON envelope — PJPV violation, skipping", inv.id
            )
            continue
        total = Decimal(str(totals_env.get('total', 0)))
        recorded_balance = Decimal(str(totals_env.get('balance', 0)))

        # Sum cash applied to this invoice
        pay_filter = Q(invoice_id=inv.id)
        cash_entries_applied = (
            Cash.objects.filter(pay_filter)
            .aggregate(total_paid=Sum('amount'))['total_paid'] or 0
        )
        cash_entries_applied = Decimal(str(cash_entries_applied))

        expected_balance = total - cash_entries_applied
        diff = abs(recorded_balance - expected_balance)

        if diff > Decimal('0.01'):
            mismatches.append({
                'invoice_id': inv.id,
                'ida': inv.ida,
                'total': float(total),
                'recorded_balance': float(recorded_balance),
                'expected_balance': float(expected_balance),
                'diff': float(diff),
            })

            _create_observation(
                category='anomaly',
                model_name='invoice',
                record_id=inv.id,
                message=f"Invoice {inv.ida} balance mismatch: "
                        f"recorded=${recorded_balance:.2f} expected=${expected_balance:.2f}",
                detail=f"Total: ${total:.2f}, Cash applied: ${cash_entries_applied:.2f}. "
                       f"Difference: ${diff:.2f}.",
                dedup_key=f"inv_balance_mismatch_{inv.id}",
                priority=1,
            )
            observations += 1

    return {
        'invoices_checked': min(invoices.count(), 500),
        'mismatches': len(mismatches),
        'observations': observations,
    }


def check_unapplied_cash_entries() -> dict:
    """Find cash that aren't applied to any invoice."""
    from apps.transactions.models import Cash

    observations = 0

    # Cash with status=completed but no invoice link
    completed_cash_entries = Cash.objects.filter(
        status='complete',
    ).only('id', 'ida', 'amount', 'status', 'invoice_id', 'refs')

    unapplied_count = 0
    for cash in completed_cash_entries[:200]:
        # Check FK first, then refs.links
        has_invoice = bool(cash.invoice_id)
        if not has_invoice:
            refs = cash.refs if isinstance(cash.refs, dict) else {}
            links = refs.get('links', {})
            has_invoice = bool(links.get('invoice'))

        if not has_invoice:
            unapplied_count += 1
            _create_observation(
                category='anomaly',
                model_name='cash',
                record_id=cash.id,
                message=f"Cash #{cash.id} ({cash.ida}) completed but not applied to any invoice",
                detail=f"Status: {cash.status}, Amount: {cash.amount}. "
                       f"This cash may need to be applied to an invoice.",
                dedup_key=f"unapplied_cash_{cash.id}",
                priority=1,
            )
            observations += 1

    return {
        'unapplied_found': unapplied_count,
        'observations': observations,
    }


def check_orphan_ledger_entries() -> dict:
    """Find ledger entries that reference non-existent transactions."""
    from apps.accounts.models import Ledger
    from apps.transactions.models import Invoice

    observations = 0

    # Ledger entries linked to invoices
    invoice_ledgers = Ledger.objects.filter(
        model_name='invoice', parent_id__isnull=False
    ).values_list('parent_id', flat=True)

    if invoice_ledgers:
        # Find which parent_ids don't exist in Invoice
        existing_ids = set(Invoice.objects.filter(
            id__in=list(invoice_ledgers)
        ).values_list('id', flat=True))

        orphans = [pid for pid in invoice_ledgers if pid not in existing_ids]

        if orphans:
            _create_observation(
                category='anomaly',
                model_name='ledger',
                message=f"{len(orphans)} ledger entries reference deleted invoices",
                detail=f"Parent IDs with no matching invoice: {orphans[:20]}. "
                       f"These may need to be voided or reassigned.",
                dedup_key=f"orphan_ledger_invoice_{len(orphans)}",
                priority=1,
            )
            observations += 1

    orphan_count = len(orphans) if invoice_ledgers and 'orphans' in locals() else 0
    return {
        'orphans_found': orphan_count,
        'observations': observations,
    }


def check_aging_anomalies() -> dict:
    """Find significantly past-due invoices with no recent activity."""
    from apps.accounts.models import Ledger

    observations = 0
    now = timezone.now()

    # Ledger entries past due by more than 90 days and still owed. is_cleared/is_void
    # were filtered here too; nothing ever set either, and what is still owed is
    # value_available (fixed 2026-09-20).
    past_due = Ledger.objects.filter(
        dt_due__lt=now - timezone.timedelta(days=90),
        value_available__gt=0,
    ).select_related('org')

    count = past_due.count()
    if count > 0:
        # Group by org for a cleaner observation
        org_totals = past_due.values('org__id', 'org__name').annotate(
            total_due=Sum('value_available'),
            count=Count('id'),
        ).order_by('-total_due')[:20]

        detail_lines = []
        for ot in org_totals:
            org_name = ot.get('org__name', 'Unknown')
            detail_lines.append(
                f"  {org_name}: {ot['count']} entries, ${ot['total_due']:.2f}"
            )

        _create_observation(
            category='alert',
            model_name='ledger',
            message=f"{count} ledger entries past due >90 days with open balances",
            detail="By organization:\n" + "\n".join(detail_lines),
            dedup_key=f"aging_90day_{now.strftime('%Y-%W')}",  # weekly dedup
            priority=1,
        )
        observations += 1

    return {
        'past_due_90_count': count,
        'observations': observations,
    }


def check_expense_for_a_bill() -> dict:
    """Ask about a payment posted as an expense whose vendor also has a bill not fully paid.

    Bill, 2026-12-20 (Q420): "users may pay a vendor by their checkbook, load the expense records, then
    create a purchase document." Nobody then applies the payment, so nothing refuses it: the expense and
    the bill both stand, and the cost is counted twice. This asks and changes nothing. A vendor with no
    open bill (fuel) is not asked about; an expense that names no vendor cannot be matched, and is counted.
    """
    from apps.accounts.services.journalize import expense_postings
    from apps.transactions.models import Cash

    expenses = (Cash.objects.filter(pk__in=expense_postings().values('source_id')).exclude(available=0)
                .exclude(status__in=['failed', 'canceled']).select_related('vendor').order_by('pk'))
    no_vendor = expenses.filter(vendor__isnull=True, customer__isnull=True).count()
    with_vendor = list(expenses.filter(vendor__isnull=False))
    bills = _open_bills({cash.vendor_id for cash in with_vendor})

    questions = []
    for cash in with_vendor:
        paid = -cash.available
        words = set((cash.reference_number or '').lower().replace('#', ' ').replace(',', ' ').split())
        ranked = [(bool(words & bill['names']), paid in (bill['open'], bill['total']),
                   -abs(bill['open'] - paid), bill) for bill in bills.get(cash.vendor_id, [])]
        if ranked:
            same_reference, same_amount, _, bill = max(ranked, key=lambda r: r[:3])
            questions.append((same_reference or same_amount, same_reference, same_amount, cash, bill, len(ranked)))
    questions.sort(key=lambda q: q[:3], reverse=True)                    # the likely ones first

    observations = 0
    for likely, same_reference, same_amount, cash, bill, count in questions:
        why = [text for yes, text in ((same_reference, 'the reference number matches'),
                                      (same_amount, 'the amounts are equal')) if yes]
        observations += _create_observation(
            category='anomaly',
            model_name='cash',
            record_id=cash.id,
            message=f"Is this payment for this bill? Cash #{cash.id} ({cash.ida}) ${-cash.available:.2f}, posted as "
                    f"an expense, and {bill['model']} #{bill['id']} ({bill['ida']}) with ${bill['open']:.2f} open "
                    f"are both {cash.vendor.company}",
            detail=f"{'Likely: ' + ' and '.join(why) if why else 'The amounts differ'}. "
                   f"{f'The vendor has {count} open bills; this is the closest. ' if count > 1 else ''}"
                   f"If it is, the cost is counted twice: ask an admin to unjournalize the payment, mark it as "
                   f"a prepayment, then apply it to the receipt. If not, nothing is wrong.",
            dedup_key=f"expense_for_bill_{cash.id}_{bill['key']}",
            priority=1 if likely else 0,
        )

    if no_vendor:
        observations += _create_observation(
            category='anomaly',
            model_name='cash',
            message=f"{no_vendor} payments posted as an expense name no vendor",
            detail="They cannot be matched to a bill, so a cost counted twice among them would not be noticed. "
                   "Name the vendor on a payment for it to be checked.",
            dedup_key=f"expense_no_vendor_{timezone.now().strftime('%Y-%W')}",  # weekly dedup
            priority=0,
        )

    return {
        'expenses_checked': len(with_vendor),
        'possible_bills': len(questions),
        'no_vendor': no_vendor,
        'observations': observations,
    }


def _open_bills(vendor_ids) -> dict:
    """{vendor_id: [bill]}: each receipt and purchase not fully paid. A purchase is paid through its
    receipts, so one with an open receipt is that receipt's question, and one closed after receiving asks
    no more. ``key`` is the purchase's when there is one: receiving it later is not a second question."""
    from apps.transactions.models import Purchase, Receipt

    def money(doc, name):
        return Decimal(str((doc.totals or {}).get(name) or 0)).quantize(Decimal('0.01'))

    bills, received = {}, {}                        # received: {purchase_id: [paid so far, has an open receipt]}

    def add(doc, model, still_open, key):
        bills.setdefault(doc.vendor_id, []).append({
            'model': model, 'id': doc.pk, 'ida': doc.ida, 'open': still_open, 'total': money(doc, 'total'),
            'key': key, 'names': {(doc.ida or '').lower()} - {''}})

    for receipt in Receipt.objects.filter(vendor_id__in=vendor_ids).exclude(status='canceled').order_by('pk'):
        purchase_id = receipt.parent_id if receipt.parent_model == 'purchase' else None
        balance = money(receipt, 'balance')
        if purchase_id:
            so_far = received.setdefault(purchase_id, [Decimal('0'), False])
            so_far[0] += money(receipt, 'paid')
            so_far[1] = so_far[1] or balance > 0
        if balance > 0:
            add(receipt, 'receipt', balance, f'purchase_{purchase_id}' if purchase_id else f'receipt_{receipt.pk}')
    for purchase in Purchase.objects.filter(vendor_id__in=vendor_ids).exclude(status='canceled').order_by('pk'):
        paid, has_open_receipt = received.get(purchase.pk, (Decimal('0'), False))
        still_open = money(purchase, 'total') - paid
        if has_open_receipt or still_open <= 0 or (purchase.pk in received and purchase.status == 'complete'):
            continue
        add(purchase, 'purchase', still_open, f'purchase_{purchase.pk}')
    return bills


# ── Helpers ──────────────────────────────────────────────────────────

def _create_observation(category, model_name, message, detail='',
                        record_id=None, dedup_key='', priority=0) -> bool:
    """Create an AliceObservation, deduped. True when one was made."""
    try:
        from apps.ai_assistant.models.alice import AliceObservation

        if dedup_key:
            if AliceObservation.objects.filter(
                dedup_key=dedup_key, resolved=False
            ).exists():
                return False

        AliceObservation.objects.create(
            category=category,
            source='alice',
            priority=priority,
            message=message,
            detail=detail,
            target_model=model_name,
            record_id=record_id,
            dedup_key=dedup_key,
        )
        return True
    except Exception as e:
        logger.warning("Failed to create accounting observation: %s", e)
        return False
