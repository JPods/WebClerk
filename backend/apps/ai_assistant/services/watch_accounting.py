"""
Alice Accounting Watchdog — Detect GL imbalances and cash anomalies.

Scans for:
1. GL journal batches where debits != credits
2. Invoices and receipts whose received, paid or balance is not what their applications say
3. Cash with money not applied, received or paid out
4. Ledger entries whose invoice, receipt or cash is gone
5. Aging anomalies (past-due invoices with no collection action)
6. Payments posted as an expense whose vendor also has an open receipt or purchase

Every record is read: no check stops at a number of them, and what a check cannot judge it counts and
says. Creates AliceObservation records (watch_report) for anything out of balance.

Called by: accounting_watchdog_task (Celery, nightly)
"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from django.db.models import Count, Q, Sum
from django.utils import timezone

from apps.ai_assistant.services.watch_report import BATCH, observe, observe_all, run_checks, this_week

PENNY = Decimal('0.01')


def run_accounting_watchdog() -> dict:
    """Run all accounting checks. Returns summary of findings."""
    return run_checks('accounting', {
        'gl_balance': check_gl_balance,
        'invoice_balance': check_invoice_balances,
        'unapplied_cash_entries': check_unapplied_cash_entries,
        'orphan_ledger': check_orphan_ledger_entries,
        'aging': check_aging_anomalies,
        'expense_for_a_bill': check_expense_for_a_bill,
    })


def check_gl_balance() -> dict:
    """Debits equal credits: in each journal batch, and, for the rows in no batch, in each document."""
    from apps.accounts.models import GlJournal

    sums = {'total_debit': Sum('debit'), 'total_credit': Sum('credit'), 'entry_count': Count('id')}
    unbatched = Q(batch_id='') | Q(batch_id__isnull=True)
    groups = [(f"GL batch {row['batch_id']}", f"gl_imbalance_{row['batch_id']}", row)
              for row in GlJournal.objects.exclude(unbatched).order_by().values('batch_id').annotate(**sums)]
    batches = len(groups)
    groups += [(f"GL entries of {row['source_model'] or 'no document'} {row['source_id'] or ''}".rstrip(),
                f"gl_imbalance_{row['source_model']}_{row['source_id']}", row)
               for row in GlJournal.objects.filter(unbatched).order_by()
               .values('source_model', 'source_id').annotate(**sums)]

    found = []
    for name, key, row in groups:
        debit, credit = (Decimal(str(row[k] or 0)) for k in ('total_debit', 'total_credit'))
        if abs(debit - credit) > PENNY:
            found.append(dict(
                category='anomaly', model_name='gljournal', priority=2, dedup_key=key,
                message=f"{name} imbalanced: debits=${debit:.2f} credits=${credit:.2f} "
                        f"diff=${abs(debit - credit):.2f}",
                detail=f"It has {row['entry_count']} entries. Debits and credits must balance within $0.01."))
    return {'batches_checked': batches, 'documents_checked': len(groups) - batches, 'imbalanced': len(found),
            'observations': observe_all(found, 'gl_imbalance', '{n} journal batches or documents do not balance')}


def check_invoice_balances() -> dict:
    """Every invoice and receipt against its applications, by the one check of them
    (balance_checker.check_document_settlement). This summed the cash whose invoice field names the
    invoice, so money applied from another payment, a write-off, or a payment split over invoices read as
    a mismatch, and a real one could hide."""
    from apps.core.services.balance_checker import check_document_settlement
    from apps.transactions.models import Invoice, Receipt

    by_document = defaultdict(list)
    for finding in check_document_settlement():
        by_document[finding['model'], finding['record_id']].append(finding)
    found = [dict(
        category='anomaly', model_name=model, record_id=pk, priority=1,
        dedup_key=f"{'inv' if model == 'invoice' else model}_balance_mismatch_{pk}",
        message=findings[0]['message'], detail='\n'.join(f['message'] for f in findings))
        for (model, pk), findings in by_document.items()]
    return {'invoices_checked': Invoice.objects.count(), 'receipts_checked': Receipt.objects.count(),
            'mismatches': len(found),
            'observations': observe_all(found, 'balance_mismatch',
                                        '{n} invoices and receipts disagree with their applications')}


def check_unapplied_cash_entries() -> dict:
    """Every cash with money not applied, received or paid out: its own ``available`` says so, whatever
    it is linked to. Cash that holds no money (declined, a card not yet charged) has none to apply, and
    cash paid out as an expense is on nobody's account: both are counted, not reported one by one."""
    from apps.accounts.services.terms_ledger import cash_account_of
    from apps.transactions.models import Cash

    found, expenses, no_money, checked = [], 0, 0, 0
    for cash in Cash.objects.select_related('invoice').order_by('pk').iterator(chunk_size=BATCH):
        checked += 1
        if not cash.available:
            continue
        if not cash.holds_money:
            no_money += 1
        elif cash_account_of(cash, cash.invoice) is None:
            expenses += 1
        else:
            found.append(dict(
                category='anomaly', model_name='cash', record_id=cash.id, priority=1,
                dedup_key=f"unapplied_cash_{cash.id}",
                message=f"Cash #{cash.id} ({cash.ida}) has ${cash.available:.2f} of ${cash.amount:.2f} "
                        f"{'received' if cash.amount > 0 else 'paid out'} not applied",
                detail=f"Status: {cash.status}. It may need to be applied, or be left on account.",
                links={'cash': [cash.id]}, amount=cash.available))
    return {'cash_checked': checked, 'unapplied_found': len(found), 'expenses': expenses, 'no_money': no_money,
            'observations': observe_all(
                found, 'unapplied_cash', '{n} payments have money not applied',
                note=f'{expenses} more were paid out as expenses, with nothing to apply.' if expenses else '')}


def check_orphan_ledger_entries() -> dict:
    """Ledger entries of each kind whose document is gone, or that name none."""
    from apps.accounts.models import Ledger
    from apps.transactions.models import Cash, Invoice, Receipt

    total = observations = 0
    documents = {'invoice': Invoice, 'receipt': Receipt, 'cash': Cash}
    kinds = [(name, Ledger.objects.filter(model_name=name)
              .filter(Q(parent_id__isnull=True) | ~Q(parent_id__in=model.objects.values('pk'))))
             for name, model in documents.items()]
    kinds.append(('unknown', Ledger.objects.exclude(model_name__in=documents)))
    for name, rows in kinds:
        orphans = list(rows.order_by('pk').values_list('pk', 'parent_id'))
        if not orphans:
            continue
        total += len(orphans)
        observations += observe(
            category='anomaly', model_name='ledger', priority=1, dedup_key=f"orphan_ledger_{name}_{len(orphans)}",
            message=f"{len(orphans)} ledger entries reference deleted {name}s" if name in documents
            else f"{len(orphans)} ledger entries name no known kind of document",
            detail='Ledger entry (its document): ' + ', '.join(f'{pk} ({parent})' for pk, parent in orphans)
                   + '. A ledger entry echoes its document; rebuild the ledger of the customer or vendor.')
    return {'orphans_found': total, 'observations': observations}


def check_aging_anomalies() -> dict:
    """Ledger entries past due by more than 90 days and still owed, by customer or vendor; and those still
    owed that carry no due date, which can never read as late."""
    from apps.accounts.models import Ledger

    owed = Ledger.objects.filter(value_available__gt=0).select_related('org', 'contact')
    late = owed.filter(dt_due__lt=timezone.now() - timezone.timedelta(days=90))
    undated = owed.filter(dt_due__isnull=True).exclude(model_name='cash')       # a payment is never due
    observations, counts = 0, {}
    for key, rows, says, wanted in (
            ('aging_90day', late, 'ledger entries past due >90 days with open balances', 'past_due_90_count'),
            ('aging_undated', undated, 'ledger entries are still owed and have no due date', 'undated_count')):
        by_party = defaultdict(lambda: [Decimal('0'), 0])
        for row in rows.order_by('pk').iterator(chunk_size=BATCH):
            party = (row.org and (row.org.company or f'org {row.org_id}')) or (
                row.contact and (row.contact.email or f'contact {row.contact_id}')) or 'names nobody'
            tally = by_party['we owe' if row.source == 'AP' else 'owes us', str(party)]
            tally[0] += Decimal(str(row.value_available))
            tally[1] += 1
        counts[wanted] = sum(n for _, n in by_party.values())
        if by_party:
            lines = [f"  {party} ({side}): {n} entries, ${total:.2f}" for (side, party), (total, n)
                     in sorted(by_party.items(), key=lambda kv: -kv[1][0])]
            observations += observe(
                category='alert', model_name='ledger', priority=1, dedup_key=f"{key}_{this_week()}",
                message=f"{counts[wanted]} {says}", detail='By customer or vendor:\n' + '\n'.join(lines))
    return {**counts, 'observations': observations}


def check_expense_for_a_bill() -> dict:
    """Ask about a payment posted as an expense whose vendor also has a bill not fully paid.

    Bill, 2026-12-20 (Q420): "users may pay a vendor by their checkbook, load the expense records, then
    create a purchase document." Nobody then applies the payment, so nothing refuses it: the expense and
    the bill both stand, and the cost is counted twice. This asks and changes nothing. A vendor with no
    open bill (fuel) is not asked about; an expense that names no vendor cannot be matched, and is counted.
    """
    from apps.accounts.services.journalize import expense_postings
    from apps.accounts.services.expense_to_payable import posted_expense
    from apps.transactions.models import Cash

    expenses = (Cash.objects.filter(pk__in=expense_postings().values('source_id'))
                .exclude(status__in=['failed', 'canceled']).select_related('vendor').order_by('pk'))
    no_vendor = expenses.filter(vendor__isnull=True, customer__isnull=True).count()
    refunds = expenses.filter(vendor__isnull=True, customer__isnull=False).count()    # paid to a customer
    with_vendor, counted_twice = [], []
    for cash in expenses.filter(vendor__isnull=False):
        left = posted_expense(cash)[1]                  # what its bills have not taken from the expense
        if left > -cash.available:
            counted_twice.append(cash)
        elif left:
            with_vendor.append(cash)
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

    # Applied to a bill and the whole cost still an expense (before Q422 moved it): no question, it is so.
    observations = observe_all([dict(
        category='anomaly', model_name='cash', record_id=cash.id, priority=2,
        dedup_key=f"expense_and_bill_{cash.id}",
        message=f"Cash #{cash.id} ({cash.ida}) ${-cash.amount:.2f} is posted as an expense and applied to a "
                f"receipt of {cash.vendor.company}: the cost is counted twice",
        detail="Ask an admin to unjournalize the payment, then journalize it again: it then pays the bill.",
        links={'cash': [cash.id]}, amount=-cash.amount)
        for cash in counted_twice], 'expense_and_bill', '{n} payments posted as an expense also pay a receipt')

    asked = []
    for likely, same_reference, same_amount, cash, bill, count in questions:
        why = [text for yes, text in ((same_reference, 'the reference number matches'),
                                      (same_amount, 'the amounts are equal')) if yes]
        asked.append(dict(
            category='anomaly',
            model_name='cash',
            record_id=cash.id,
            message=f"Is this payment for this bill? Cash #{cash.id} ({cash.ida}) ${-cash.available:.2f}, posted as "
                    f"an expense, and {bill['model']} #{bill['id']} ({bill['ida']}) with ${bill['open']:.2f} open "
                    f"are both {cash.vendor.company}",
            detail=f"{'Likely: ' + ' and '.join(why) if why else 'The amounts differ'}. "
                   f"{f'The vendor has {count} open bills; this is the closest. ' if count > 1 else ''}"
                   f"If it is, apply it to the receipt (receive the purchase first): the cost then "
                   f"moves off the expense and is counted once. If not, nothing is wrong.",
            links={'cash': [cash.id], bill['model']: [bill['id']]},
            amount=-cash.available,
            dedup_key=f"expense_for_bill_{cash.id}_{bill['key']}",
            priority=1 if likely else 0,
        ))
    observations += observe_all(asked, 'expense_for_bill',
                                'Are these {n} payments, posted as expenses, for bills still open?')

    if no_vendor:
        observations += observe(
            category='anomaly',
            model_name='cash',
            message=f"{no_vendor} payments posted as an expense name no vendor",
            detail="They cannot be matched to a bill, so a cost counted twice among them would not be noticed. "
                   "Name the vendor on a payment for it to be checked.",
            dedup_key=f"expense_no_vendor_{this_week()}",  # weekly dedup
            priority=0,
        )

    return {
        'expenses_checked': len(with_vendor) + len(counted_twice),
        'counted_twice': len(counted_twice),
        'possible_bills': len(questions),
        'no_vendor': no_vendor,
        'customer_refunds': refunds,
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
