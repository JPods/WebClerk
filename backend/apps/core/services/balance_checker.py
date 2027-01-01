"""Does inventory and cash balance? One read-only answer, for Alice and for people.

Bill, 2026-09-21: *"A dedicated function for Alice of balance_checker would be very
helpful"* and *"pending records should be powerful for this."*

Every check here is an **invariant or an independent axis**, never a recomputation done
the way the writer does it. A checker that derives a figure with the writer's formula
shares the writer's bug and reports clean: that is how the AP sign error survived
``in_step`` (recheck 3, 2026-09-20). So:

- **Inventory — the Pending journal.** ``Item.quantity`` is a running total the applier
  moves one delta at a time. The applied Pendings are the journal behind it. Every bucket
  must equal Σ its applied Pendings since the item's last epoch (a reset marks earlier
  Pendings ``config.epoch``). A writer that moves a bucket without a Pending, or a Pending
  that applied twice, shows here and nowhere else.
- **Inventory — the layers.** on_hand + Σ open deficit must equal Σ (received − issued −
  scrapped) over the item's layers, and each layer must lie in its own range. A deficit
  still open once on_hand is back to ≥ 0 is a fault (the receipt did not fill it).
- **Inventory — in process.** quantity.in_process must equal Σ metadata.on_assembly, the
  pointers to the workorder lines holding the parts.
- **Inventory — not tracked.** An item with flags.not_tracked (labor, freight estimates)
  holds no layer and no bucket (Bill, 2026-09-22).
- **Inventory — commitments.** on_qt / on_so / on_po / on_wo against the open documents
  (``commitment_gaps``: the same function the repair uses).
- **Cash — every Cash's stored available against its Pendings** (Bill, 2026-09-25): available
  = amount − Σ applied AR + Σ applied AP − refunds, the same rule inventory buckets follow.
  Summing is not "the writer's formula twice": it compares the *stored* number to the
  journal, and a stored number can drift while the formula is fine (wc_demo cash 58–60 sat
  at 0.00 for weeks; their Pendings said 1,663.00). Every Cash is checked, with or without
  a customer or vendor. Then the org invariants and ledger echoes in
  ``compute_org_summary`` / ``compute_vendor_summary``.
- **Every refund of a posted Cash is in the journal** (``check_refund_entries``): one recorded with no entry of its
  own leaves the bank and the receivables wrong by the refund.
- **Cash Pendings that say processed but not applied** (state still ``pending`` with
  ``dt_processed`` set): money the record promises and the books never count.
- **Stored balances.** Each customer's and vendor's stored due, aging, unapplied cash, net and summary
  (``financial``) against its records (``check_stored_balances``): the financial panel and the credit
  check read the stored figures.
- **Cash on the right account.** Cash that names no customer is on its invoice's customer's account;
  its ledger row is on that org (``check_cash_row_orgs``).
- **Pendings that should have applied and did not.** A Pending with a handler that is still
  unprocessed after ``stuck_minutes`` is money or stock that the record says moved and the
  books say did not.

- **Lines at no cost, for the users to fix.** An open purchase, order, quote or work order
  line whose unit cost is 0 while its item has a cost (``check_line_costs``). Lines saved before
  the server filled a cost nobody sent were stored at 0, and still flow on: the purchase line is
  received at 0, the order line builds at 0, and the layer and the average follow (final review
  7). Nothing rewrites them, because a cost of 0 somebody typed looks the same. Listed here, by
  the scrub that already runs, so a person sets the cost or leaves a true 0. It is data to
  fix and not an imbalance: such a finding does not make ``balanced`` false (ADVISORY).

- **Documents that ended and still stand** (``check_ended_documents``): void, canceled or marked delete, though
  they are posted, or their goods, value, money or erosion records never went back (services/ended.py). They can no longer end so
  (Bill, Q849); these are from before. Goods that moved are advice; a figure that still counts is an imbalance.
- **The ledger is its documents** (``check_ledger_is_its_documents``): what a customer's or vendor's ledger rows
  hold is their unpaid balances less their payments not yet applied, and no row stands for a record that is gone.
- **Packages** (``check_packages``): each names an order and an invoice that are there, and no order
  line has more in its packages than was ordered. A missing invoice is advice, and so is more in packages
  unless more was invoiced than ordered too.

A check that raises does not stop the others and is never read as clean: its area is one finding, ``check.could_not_run``.
What each kind of finding compares, and what a person does about it, is ``EXPLAINED``. People run all of it as the
Balance Check report (``balance_report.py``, readmes/balance_check.md); ``manage.py check_balances`` and Alice call the
same ``check_balances``.

Nothing here writes. A finding is data; a person (or a reset on demo data) repairs.
"""
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal

from django.apps import apps as dj_apps
from django.db.models import Q

from apps.core.models.pending import CASH_PURPOSES, LEDGER_SYNC_PURPOSE

BUCKETS = ('on_hand', 'allocated', 'on_so', 'on_po', 'on_wo', 'on_qt', 'on_in', 'on_rc', 'in_process')
TOLERANCE = Decimal('0.0001')
STUCK_MINUTES = 10


class Unreadable(ValueError):
    """A value where a figure is expected that is no number. Never counted as 0: a figure nobody could read is not
    known to balance."""

    def __init__(self, value):
        super().__init__(f'{value!r} is not a number')
        self.value = value


def _d(value) -> Decimal:
    """A stored figure as a Decimal. Nothing (None, '', 0, an empty holder) is 0. Anything else that is not a finite
    number raises Unreadable: where one record is being read, it becomes that record's ``check.could_not_read``
    finding and the next record is read; inside a sum it stops the area, which is then ``check.could_not_run``."""
    if not value:
        return Decimal('0')
    try:
        number = Decimal(str(value))
    except Exception:
        raise Unreadable(value) from None
    if isinstance(value, bool) or not number.is_finite():
        raise Unreadable(value)
    return number


def _money(value) -> str:
    """A money figure in a message: two decimals, never a float's own spelling (-100.0)."""
    return f'{_d(value):.2f}'


def _quantity(value) -> str:
    """A quantity in a message: as short as it is exact (3, 2.5)."""
    number = _d(value).normalize()
    return format(number.quantize(Decimal(1)) if number == number.to_integral() else number, 'f')


def _finding(check, model, record_id, message, *, ida=None, field=None, have=None, expect=None, also=()):
    """One difference. ``also`` names the other records involved, as (model, id) pairs: a reader opens them."""
    out = {'check': check, 'model': model, 'record_id': record_id, 'ida': ida, 'message': message}
    if involved := [{'model': m, 'record_id': pk} for m, pk in also if pk]:
        out['also'] = involved
    if field is not None:
        out['field'] = field
    if have is not None:
        out.update(have=float(have), expect=float(expect), gap=float(_d(have) - _d(expect)))
    return out


def _unread(model, record_id, error, ida=None):
    """The finding for one record a figure of which could not be read."""
    return _finding(COULD_NOT_READ, model, record_id, f"{model} {ida or record_id}: {error}, where a figure is expected. "
                    f"Nothing of this record was compared, so it is not known to balance.", ida=ida)


def _pending_data(pending) -> dict:
    """What the applier applies: ``changes`` when it is a dict, else ``config``.

    The same selection ``Pending._apply_inventory`` makes — a selection, not a formula.
    """
    if isinstance(pending.changes, dict) and pending.changes:
        return pending.changes
    return pending.config if isinstance(pending.config, dict) else {}


def _named_by(changes) -> list:
    """The payment and the document a cash Pending names, as (model, id) pairs."""
    changes = changes if isinstance(changes, dict) else {}
    return [(key.removesuffix('_id'), changes.get(key)) for key in ('cash_id', 'invoice_id', 'receipt_id')]


def check_inventory(item_id=None) -> tuple[list, dict]:
    Item = dj_apps.get_model('products', 'Item')
    Pending = dj_apps.get_model('core', 'Pending')
    InventoryLayer = dj_apps.get_model('products', 'InventoryLayer')
    from apps.core.models.pending import DEFICIT_PURPOSE, INVENTORY_PURPOSES
    from apps.products.management.commands.rebuild_commitment_buckets import commitment_gaps

    items = Item.objects.all()
    if item_id:
        items = items.filter(pk=item_id)
    items = {i.pk: i for i in items}
    findings = []

    # The journal: Σ applied Pendings per item per bucket, since the last epoch.
    journal = defaultdict(lambda: dict.fromkeys(BUCKETS, Decimal('0')))
    pendings = (Pending.objects.filter(model_name='item', purpose__in=INVENTORY_PURPOSES,
                                       dt_processed__gt=0)
                .exclude(config__has_key='epoch'))
    if item_id:
        pendings = pendings.filter(record_id=str(item_id))
    for p in pendings.iterator():
        try:
            pk = int(p.record_id)
        except (TypeError, ValueError):
            continue
        data = _pending_data(p)
        for bucket in BUCKETS:
            journal[pk][bucket] += _d(data.get(bucket))

    # Open shortages: an issue that took on_hand below 0 left a deficit Pending open until
    # receipts fill it. The shelf is short by exactly that much (Bill, 2026-09-21).
    deficit = defaultdict(Decimal)
    deficits = Pending.objects.filter(purpose=DEFICIT_PURPOSE, dt_processed=0)
    if item_id:
        deficits = deficits.filter(record_id=str(item_id))
    for p in deficits.iterator():
        try:
            deficit[int(p.record_id)] += p.incremental_remaining('deficit_qty')
        except (TypeError, ValueError):
            continue

    # The shelf: Σ remaining over each item's layers, and each layer in its own range.
    shelf = defaultdict(Decimal)
    layers = InventoryLayer.objects.all()
    if item_id:
        layers = layers.filter(item_id=item_id)
    for layer in layers.iterator():
        try:
            q = layer.quantity or {}
            received, issued, scrapped = _d(q.get('received')), _d(q.get('issued')), _d(q.get('scrapped'))
            shelf[layer.item_id] += received - issued - scrapped
            if received < 0 or issued < 0 or scrapped < 0 or issued + scrapped > received + TOLERANCE:
                findings.append(_finding(
                    'inventory.layer_range', 'inventorylayer', layer.pk,
                    f"layer {layer.pk} (item {layer.item_id}): received {received}, issued {issued}, "
                    f"scrapped {scrapped} — out more than came in", also=[('item', layer.item_id)]))
        except Unreadable as e:
            findings.append(_unread('inventorylayer', layer.pk, e, None))

    for pk, item in items.items():
        try:
            quantity = item.quantity or {}
            label = item.ida or item.name
            for bucket in BUCKETS:
                have, expect = _d(quantity.get(bucket)), journal[pk][bucket]
                if abs(have - expect) > TOLERANCE:
                    findings.append(_finding(
                        'inventory.pending_journal', 'item', pk,
                        f"item {label}: {bucket} {have} but its applied Pendings sum to {expect} "
                        f"— a change with no Pending, or a Pending applied twice",
                        ida=label, field=bucket, have=have, expect=expect))
            on_hand, allocated = _d(quantity.get('on_hand')), _d(quantity.get('allocated'))
            available = _d(quantity.get('available'))
            if abs(available - (on_hand - allocated)) > TOLERANCE:
                findings.append(_finding(
                    'inventory.available', 'item', pk,
                    f"item {label}: available {available} ≠ on_hand {on_hand} − allocated {allocated}",
                    ida=label, field='available', have=available, expect=on_hand - allocated))
            if abs(on_hand + deficit[pk] - shelf[pk]) > TOLERANCE:
                findings.append(_finding(
                    'inventory.layers', 'item', pk,
                    f"item {label}: on_hand {on_hand} + open deficit {deficit[pk]} but its layers "
                    f"hold {shelf[pk]}",
                    ida=label, field='on_hand', have=on_hand + deficit[pk], expect=shelf[pk]))
            if deficit[pk] > TOLERANCE and on_hand >= 0:
                findings.append(_finding(
                    'inventory.deficit_stale', 'item', pk,
                    f"item {label}: on_hand {on_hand} is back, but {deficit[pk]} of deficit is still "
                    f"open — the receipt that restored it did not fill the deficit",
                    ida=label, field='on_hand', have=deficit[pk], expect=0))
            on_assembly = sum((_d(e.get('quantity')) for e in ((item.metadata or {}).get('on_assembly')
                               or []) if isinstance(e, dict)), Decimal('0'))
            in_process = _d(quantity.get('in_process'))
            if abs(in_process - on_assembly) > TOLERANCE:
                findings.append(_finding(
                    'inventory.in_process', 'item', pk,
                    f"item {label}: in_process {in_process} but metadata.on_assembly points at "
                    f"{on_assembly}", ida=label, field='in_process', have=in_process, expect=on_assembly))
            if item.is_not_tracked:
                held = ', '.join(f'{b} {_quantity(quantity.get(b))}' for b in BUCKETS if abs(_d(quantity.get(b))) > TOLERANCE)
                if held or abs(shelf[pk]) > TOLERANCE:
                    findings.append(_finding(
                        'inventory.not_tracked_stock', 'item', pk,
                        f"item {label} is not tracked (flags.not_tracked) but holds {held or 'nothing'} in its buckets "
                        f"and {_quantity(shelf[pk])} in layers", ida=label))
        except Unreadable as e:
            findings.append(_unread('item', pk, e, item.ida or item.name))

    for gap in commitment_gaps(item_id):
        findings.append(_finding(
            'inventory.commitments', 'item', gap['item_id'],
            f"item {gap['ida']}: {gap['bucket']} {gap['have']} but open documents commit {gap['expect']}",
            ida=gap['ida'], field=gap['bucket'], have=gap['have'], expect=gap['expect']))

    # A receipt line that put stock on the shelf must point at the layer it made.
    ReceiptLine = dj_apps.get_model('transactions', 'ReceiptLine')
    orphans = ReceiptLine.objects.filter(inventory_layer__isnull=True)
    if item_id:
        orphans = orphans.filter(Q(item_fk_id=item_id) | Q(item__item_id=item_id) | Q(item__id_num=item_id))
    for line in orphans:
        if _d((line.quantity or {}).get('active')) > 0:
            findings.append(_finding(
                'inventory.receipt_without_layer', 'receiptline', line.pk,
                f"receipt line {line.pk} (receipt {line.receipt_id}) received stock but has no layer",
                also=[('receipt', line.receipt_id)]))

    return findings, {'items': len(items), 'layers': len(shelf)}


def check_pendings(stuck_minutes=STUCK_MINUTES, item_id=None) -> tuple[list, dict]:
    """Pendings a handler should have applied and has not; plus the backlog with no handler."""
    Pending = dj_apps.get_model('core', 'Pending')
    from apps.core.models.pending import INVENTORY_PURPOSES

    cutoff = int(datetime.now(timezone.utc).timestamp() * 1000) - stuck_minutes * 60_000
    handled = Q(model_name='item', purpose__in=INVENTORY_PURPOSES) | Q(purpose__in=CASH_PURPOSES)
    stuck = Pending.objects.filter(handled, dt_processed=0, dt_created__lt=cutoff)
    if item_id:
        stuck = stuck.filter(model_name='item', record_id=str(item_id))
    findings = []
    for p in stuck:
        state = (p.changes or {}).get('state') if isinstance(p.changes, dict) else None
        if state in ('void', 'canceled'):
            continue
        findings.append(_finding(
            'pending.stuck', 'pending', p.pk,
            f"pending {p.pk} ({p.purpose}, {p.model_name} {p.record_id}) unapplied after "
            f"{p.attempts} attempts — the record says it moved, the books say it did not",
            also=[(p.model_name, p.record_id)] + _named_by(p.changes)))

    # Processed but never applied: the applier marks 'applied' and dt_processed together,
    # close_queued marks 'canceled' and dt_processed together. 'pending' with dt_processed
    # set is neither — it counts nowhere (wc_demo #850, 2026-09-25).
    limbo = Pending.objects.filter(purpose__in=CASH_PURPOSES, changes__state='pending'
                                   ).exclude(dt_processed=0)
    for p in ([] if item_id else limbo):
        c = p.changes if isinstance(p.changes, dict) else {}
        findings.append(_finding(
            'pending.limbo', 'pending', p.pk,
            f"pending {p.pk} ({p.purpose}: {c.get('amount')} from cash {c.get('cash_id')} to "
            f"{'receipt ' + str(c.get('receipt_id')) if c.get('receipt_id') else 'invoice ' + str(c.get('invoice_id'))}) "
            f"is marked processed but was never applied — it counts on neither side", also=_named_by(c)))

    # Written processed, in one transaction with the ledger and the balance it records: an open one
    # is from an older version, whose balance update failed or whose invoice had no customer.
    for p in ([] if item_id else Pending.objects.filter(purpose=LEDGER_SYNC_PURPOSE, dt_processed=0).order_by('pk')):
        findings.append(_finding(
            'pending.ledger_sync', 'pending', p.pk,
            f"pending {p.pk} (ledger-sync, invoice {p.record_id}) was left open by an older version of "
            f"WebClerk. Run manage.py rebuild_invoice_ledgers: it rebuilds each invoice's ledger, refreshes "
            f"its customer's balance and closes it.", also=[('invoice', p.record_id)]))

    backlog = defaultdict(int)
    for purpose in (Pending.objects.filter(dt_processed=0).exclude(handled)
                    .values_list('purpose', flat=True)):
        backlog[purpose or '(none)'] += 1
    return findings, {'unhandled_backlog': dict(backlog)}


def check_cash_available(org_id=None, cash_id=None) -> list:
    """Every Cash: stored ``available`` == amount − surcharge − Σ applied AR + Σ applied AP − refunds,
    and the Pendings never take it past zero (``cash.overspent``). The creation check under
    the cash row lock refuses an overspend; this warns when any path wrote one anyway —
    Rule 10: an applier never refuses, so the warning is the fail-safe (Bill, 2026-09-25)."""
    from apps.transactions.services.cash.cash_pending import available_by_journal, surcharge_in
    Cash = dj_apps.get_model('transactions', 'Cash')
    qs = Cash.objects.all()
    if org_id:
        qs = qs.filter(Q(customer_id=org_id) | Q(vendor_id=org_id))
    if cash_id:
        qs = qs.filter(pk=cash_id)
    findings = []
    for cash in qs.order_by('pk'):
        try:
            expect = available_by_journal(cash)
            have = _d(cash.available)
            amount = _d(cash.amount) - surcharge_in(cash)
            if expect < 0 and amount:
                findings.append(_finding(
                    'cash.overspent', 'cash', cash.pk,
                    f"cash {cash.pk} ({cash.ida}) of {amount} has {amount - expect} "
                    f"applied: {-expect} more than it {'paid out' if cash.is_paid_out else 'received'}",
                    ida=cash.ida, field='available', have=expect, expect=Decimal('0')))
            if abs(have - expect) > TOLERANCE:
                findings.append(_finding(
                    'cash.available', 'cash', cash.pk,
                    f"cash {cash.pk} ({cash.ida}) shows {have} available; its Pendings say {expect}",
                    ida=cash.ida, field='available', have=have, expect=expect))
        except Unreadable as e:
            findings.append(_unread('cash', cash.pk, e, cash.ida))
    return findings


def check_refund_entries(org_id=None) -> list:
    """Every posted Cash: each refund recorded on it has its journal entry (review of release/next-20261228, S1)."""
    from apps.accounts.services.refund_entry import unposted_refunds
    qs = dj_apps.get_model('transactions', 'Cash').objects.filter(metadata__has_key='refunds')
    if org_id:
        qs = qs.filter(Q(customer_id=org_id) | Q(vendor_id=org_id))
    return [_finding('cash.refund_not_posted', 'cash', cash.pk,
                     f"cash {cash.pk} ({cash.ida}) is journalized, and its refund of {_d(refund['amount_cents']) / 100:.2f} "
                     f"has no journal entry. Unjournalize this cash and journalize it again: that posts the refund with it",
                     ida=cash.ida)
            for cash in qs.order_by('pk') for refund in unposted_refunds(cash)]


def _applied_by(purpose: str, key: str, adjustment_kinds=()) -> tuple[dict, dict]:
    """Σ applied amounts per document id for one application purpose, in one query:
    ({doc_id: money}, {doc_id: adjustments})."""
    Pending = dj_apps.get_model('core', 'Pending')
    money, adjusted = defaultdict(Decimal), defaultdict(Decimal)
    for changes in (Pending.objects.filter(purpose=purpose, changes__state='applied')
                    .values_list('changes', flat=True)):
        doc_id = (changes or {}).get(key)
        if doc_id is None:
            continue
        amount = _d(changes.get('amount'))
        if changes.get('kind') in adjustment_kinds:
            adjusted[int(doc_id)] += amount
        else:
            money[int(doc_id)] += amount
    return money, adjusted


def check_document_settlement(org_id=None) -> list:
    """Every invoice and receipt: the stored settlement against its applications.

    The mirror of ``check_cash_available`` (fix #2, Fable L2 H-1): ``totals.received`` /
    ``adjusted`` (AR) and ``totals.paid`` (AP) must equal Σ their applied Pendings, and
    ``balance`` must equal total − settled − adjusted. Stored numbers are compared with the
    journal; nothing is recomputed the writer's way. wc_demo invoices 75, 96–101 read
    received 0.00 over 734.00 applied, and ``in_step`` agreed because the ledger echo was
    written from the same wrong number.
    """
    from apps.transactions.services.cash.cash_pending import ADJUSTMENT_METHODS
    Invoice = dj_apps.get_model('transactions', 'Invoice')
    Receipt = dj_apps.get_model('transactions', 'Receipt')
    findings = []
    sides = (
        (Invoice, 'invoice', 'customer_id', 'cash-application', 'invoice_id', 'received', ADJUSTMENT_METHODS),
        (Receipt, 'receipt', 'vendor_id', 'cash-application-receipt', 'receipt_id', 'paid', ()),
    )
    for Model, label, org_field, purpose, key, settle_key, adj_kinds in sides:
        money, adjusted = _applied_by(purpose, key, adj_kinds)
        qs = Model.objects.all()
        if org_id:
            qs = qs.filter(**{org_field: org_id})
        for doc in qs.only('id', 'ida', 'totals').order_by('pk'):
            try:
                t = doc.totals if isinstance(doc.totals, dict) else {}
                expect_settled = money.get(doc.pk, Decimal(0))
                have_settled = _d(t.get(settle_key))
                if abs(have_settled - expect_settled) > TOLERANCE:
                    findings.append(_finding(
                        f'{label}.{settle_key}', label, doc.pk,
                        f"{label} {doc.pk} ({doc.ida}) shows {settle_key} {have_settled}; its applications say "
                        f"{expect_settled}", ida=doc.ida, field=f'totals.{settle_key}',
                        have=have_settled, expect=expect_settled))
                stored_adj = _d(t.get('adjusted'))
                if label == 'invoice':
                    expect_adj = adjusted.get(doc.pk, Decimal(0))
                    if abs(stored_adj - expect_adj) > TOLERANCE:
                        findings.append(_finding(
                            'invoice.adjusted', label, doc.pk,
                            f"invoice {doc.pk} ({doc.ida}) shows adjusted {stored_adj}; its applications say {expect_adj}",
                            ida=doc.ida, field='totals.adjusted', have=stored_adj, expect=expect_adj))
                expect_balance = _d(t.get('total')) - have_settled - stored_adj
                if abs(_d(t.get('balance')) - expect_balance) > TOLERANCE:
                    findings.append(_finding(
                        f'{label}.balance', label, doc.pk,
                        f"{label} {doc.pk} ({doc.ida}) balance {_d(t.get('balance'))} ≠ total − {settle_key} − "
                        f"adjusted = {expect_balance}", ida=doc.ida, field='totals.balance',
                        have=_d(t.get('balance')), expect=expect_balance))
            except Unreadable as e:
                findings.append(_unread(label, doc.pk, e, doc.ida))
    return findings


def check_ledger_rows(org_id=None) -> list:
    """Every invoice and receipt: its ledger rows against its terms.

    Bill, 2026-09-26: rows per document = the instalments its terms call for, open or paid
    (``ledger.rows``), and Σ value_available of those rows = the document's balance
    (``ledger.sum``). The count is structural: a missing or doubled row shows here even
    when the money happens to add up.
    """
    from apps.accounts.services.terms_ledger import expected_ledger_rows, resolve_term
    Ledger = dj_apps.get_model('accounts', 'Ledger')
    Term = dj_apps.get_model('accounts', 'Term')
    terms = {t.ida.lower(): t for t in Term.objects.filter(is_active=True)}

    def term_of(doc):
        # One Term query for the whole check; resolve_term only for the rest (the
        # company default, and its refusal when nothing resolves).
        return terms.get((getattr(doc, 'terms', '') or '').strip().lower()) or resolve_term(doc)
    Invoice = dj_apps.get_model('transactions', 'Invoice')
    Receipt = dj_apps.get_model('transactions', 'Receipt')
    findings = []
    sides = ((Invoice, 'invoice', 'customer_id', 'invoice_id'),
             (Receipt, 'receipt', 'vendor_id', 'parent_id'))
    for Model, label, org_field, key in sides:
        rows = defaultdict(list)
        for doc_id, value in (Ledger.objects.filter(model_name=label)
                              .values_list(key, 'value_available')):
            rows[doc_id].append(_d(value))
        qs = Model.objects.all()
        if org_id:
            qs = qs.filter(**{org_field: org_id})
        for doc in qs.order_by('pk'):
            try:
                try:
                    expect = expected_ledger_rows(doc, label, term=term_of(doc))
                except ValueError as e:                  # no resolvable terms: say so
                    findings.append(_finding('ledger.terms', label, doc.pk, f"{label} {doc.pk} ({doc.ida}): {e}",
                                             ida=doc.ida))
                    continue
                have = rows.get(doc.pk, [])
                if len(have) != expect:
                    findings.append(_finding(
                        'ledger.rows', label, doc.pk,
                        f"{label} {doc.pk} ({doc.ida}) has {len(have)} ledger rows; its terms call for {expect}",
                        ida=doc.ida, field='ledger', have=len(have), expect=expect))
                if have:
                    balance = _d((doc.totals or {}).get('balance'))
                    if abs(sum(have, Decimal(0)) - balance) > TOLERANCE:
                        findings.append(_finding(
                            'ledger.sum', label, doc.pk,
                            f"{label} {doc.pk} ({doc.ida}) ledger rows hold {sum(have, Decimal(0))}; "
                            f"its balance is {balance}", ida=doc.ida, field='ledger.value_available',
                            have=sum(have, Decimal(0)), expect=balance))
            except Unreadable as e:
                findings.append(_unread(label, doc.pk, e, doc.ida))
    return findings


def check_ledger_is_its_documents(org_id=None) -> list:
    """The ledger carries, and has no weight of its own (Bill, 2026-12-29: "ledgers for a customer should exactly match that customer's
    unapplied payments and unpaid invoices"). For each customer, and each vendor on the payable side: the rows of invoices, of receipts and
    of cash against the balances and the money left to apply on those records (``ledger.account``); and each row whose record is gone
    (``ledger.no_record``). check_ledger_rows reads the same document by document, against its instalments, and a record that has ended and
    still has a row is check_ended_documents'."""
    from apps.accounts.services.terms_ledger import cash_account_of
    Ledger = dj_apps.get_model('accounts', 'Ledger')
    findings = []
    for name, key, party, worth in (('Invoice', 'invoice_id', 'customer_id', 'unpaid invoices'), ('Receipt', 'parent_id', 'vendor_id', 'unpaid receipts'),
                                    ('Cash', 'parent_id', None, 'payments not yet applied')):
        label, expect, live = name.lower(), defaultdict(Decimal), set()
        for doc in dj_apps.get_model('transactions', name).objects.select_related(*(('invoice',) if name == 'Cash' else ())).order_by('pk'):
            live.add(doc.pk)
            if name == 'Receipt' and not doc.vendor_id:
                continue                    # owed to nobody yet: no row (expected_ledger_rows)
            if name != 'Cash':
                expect[getattr(doc, party)] += _d((doc.totals or {}).get('balance'))
            elif account := cash_account_of(doc, doc.invoice):
                expect[account[1]] += _d(doc.signed_available) * (1 if account[0] == 'AP' else -1)      # record_cash's sign
        have = defaultdict(Decimal)
        for pk, org, doc_id, value in Ledger.objects.filter(model_name=label).order_by('pk').values_list('pk', 'org_id', key, 'value_available'):
            have[org] += _d(value)
            if doc_id not in live and not (org_id and org != int(org_id)):
                findings.append(_finding(
                    'ledger.no_record', 'ledger', pk, f"ledger row {pk} holds {_d(value):.2f} for {label} {doc_id}, which is gone. A row "
                    f"stands only for a record: run manage.py rebuild_invoice_ledgers, which removes it.", field='value_available', have=_d(value), expect=0))
        for org in sorted({*expect, *have}, key=lambda o: o or 0):
            if abs(have[org] - expect[org]) <= TOLERANCE or (org_id and org != int(org_id)):
                continue
            findings.append(_finding(
                'ledger.account', 'org', org, f"{f'org {org}' if org else 'no org'}: the ledger holds {have[org]:.2f} for {label}, and its {worth} come to "
                f"{expect[org]:.2f}.", field='ledger.value_available', have=have[org], expect=expect[org]))
    return findings


def check_cash_row_orgs(org_id=None) -> list:
    """Cash that names no customer, whose ledger row is not on the org its invoice puts it on: an
    invoice that changed hands without its cash following. The row is an echo: it is made again from
    the cash, never edited."""
    from apps.accounts.services.ledger_balance import cash_row_orgs
    Cash = dj_apps.get_model('transactions', 'Cash')
    Ledger = dj_apps.get_model('accounts', 'Ledger')
    on = defaultdict(set)
    for cash_id, org in Ledger.objects.filter(model_name='cash').values_list('parent_id', 'org_id'):
        on[cash_id].add(org)
    findings = []
    for cash in (Cash.objects.filter(customer_id__isnull=True, invoice_id__isnull=False, pk__in=list(on))
                 .select_related('invoice').order_by('pk')):
        have, expect = on[cash.pk], cash_row_orgs(cash)
        if have == expect or (org_id and int(org_id) not in have | expect):
            continue
        said = [', '.join(f'org {o}' for o in sorted(orgs - {None})) or 'no org' for orgs in (have, expect)]
        findings.append(_finding(
            'ledger.cash_org', 'cash', cash.pk,
            f"cash {cash.pk} ({cash.ida}) names no customer and its ledger row is on {said[0]}; its invoice "
            f"{cash.invoice_id} puts it on {said[1]}. Run manage.py rebuild_invoice_ledgers, which makes the row "
            f"again from the cash.", ida=cash.ida, field='ledger.org_id', also=[('invoice', cash.invoice_id)]))
    return findings


def check_stored_balances(org_id=None) -> list:
    """Every customer and vendor: each stored figure an invoice, receipt or cash moves (``BALANCE_FIGURES``)
    against its records, worked out by the function the refresh stores (``work_out_balances``). One
    finding per figure that differs.

    Aging moves with the calendar, so it is worked out as of the day the figures were stored, the company's day
    (regional.timezone) as the refresh that stored them counts it (aging.company_today), not the server's; the
    nightly job ages them. The other figures the refresh writes are not judged here. Open orders,
    exposure, credit available, and sales and margin by period also move when an order, a credit limit
    or an approval date is saved, which refreshes nothing: they are as of the last refresh, and a
    difference is no imbalance of the books. An org with no documents, no cash and no stored balance
    has nothing to compare."""
    from apps.accounts.services.ledger_balance import BALANCE_FIGURES, figure, work_out_balances
    from apps.core.services.door import Refused
    from apps.transactions.services.time_sheet import company_zone
    OrgBase = dj_apps.get_model('orgs', 'OrgBase')
    orgs = OrgBase.objects.filter(org_type__in=tuple(BALANCE_FIGURES))
    if org_id:
        orgs = orgs.filter(pk=org_id)
    with_records = set()
    for app, model, field in (('accounts', 'Ledger', 'org_id'), ('transactions', 'Invoice', 'customer_id'),
                              ('transactions', 'Receipt', 'vendor_id'), ('transactions', 'Cash', 'customer_id'),
                              ('transactions', 'Cash', 'vendor_id')):
        with_records |= set(dj_apps.get_model(app, model).objects.order_by().values_list(field, flat=True).distinct())
    findings = []
    for org in orgs.only('pk', 'ida', 'company', 'org_type', 'financial').order_by('pk'):
        try:
            figures = BALANCE_FIGURES[org.org_type]
            if org.pk not in with_records and not any(figure(org.financial, f) for f in figures):
                continue
            stored_on = str(figure(org.financial, 'summary.dt_computed') or '')
            try:
                as_of = datetime.fromisoformat(stored_on).astimezone(company_zone()).date() if stored_on else None
                worked_out = work_out_balances(org, as_of).model_dump()
            except Refused as e:                            # its record does not fit: every save for it is refused
                findings.append(_finding('org.stored_due', 'org', org.pk, e.message, ida=org.ida, field='financial'))
                continue
            for name in figures:
                have, expect = _d(figure(org.financial, name)), _d(figure(worked_out, name))
                if abs(have - expect) > TOLERANCE:
                    findings.append(_finding(
                        'org.stored_due', 'org', org.pk,
                        f"{org.org_type} {org.pk} ({org.ida}) stores financial.{name} as {_money(have)}; its records say {_money(expect)}. "
                        f"The financial panel and the credit check read the stored figures. Run manage.py "
                        f"reconcile_financials --org-id={org.pk}, which brings them into step.",
                        ida=org.ida, field=f'financial.{name}', have=have, expect=expect))
        except Unreadable as e:
            findings.append(_unread('org', org.pk, e, org.ida))
    return findings


def check_orphan_applications() -> list:
    """Money still applied to a cash or document that no longer exists: the journal says it
    moved, pointing nowhere.

    Rows are taken together by what they name: the same cash and the same invoice or receipt.
    Deleting a payment reverses its applications and the journal keeps both rows for good
    (``cash_door._on_cash_delete``), so rows that net to zero are settled history and no
    finding (Bill, Q718). Anything else is reported, every row of it, until somebody acts.
    Net to zero means within TOLERANCE, as everywhere here: a cent is a finding. A row with no
    amount, or 0, settles nothing: no applier writes one.
    """
    Pending = dj_apps.get_model('core', 'Pending')
    Cash = dj_apps.get_model('transactions', 'Cash')
    Invoice = dj_apps.get_model('transactions', 'Invoice')
    Receipt = dj_apps.get_model('transactions', 'Receipt')
    exists = {'cash_id': set(Cash.objects.values_list('pk', flat=True)),
              'invoice_id': set(Invoice.objects.values_list('pk', flat=True)),
              'receipt_id': set(Receipt.objects.values_list('pk', flat=True))}
    by_target = defaultdict(list)
    for p in (Pending.objects.filter(purpose__in=CASH_PURPOSES, changes__state='applied')
              .only('id', 'changes').order_by('pk')):
        target = tuple((key, int(p.changes[key])) for key in exists if p.changes.get(key) is not None)
        if any(pk not in exists[key] for key, pk in target):
            by_target[target].append((p.pk, _d(p.changes.get('amount'))))
    findings = []
    for target, rows in by_target.items():
        net = sum((amount for _, amount in rows), Decimal(0))
        readable = all(amount for _, amount in rows)
        if readable and abs(net) <= TOLERANCE:
            continue
        gone = ', '.join(f"{key.removesuffix('_id')} {pk}" for key, pk in target if pk not in exists[key])
        left = (f'{net:.2f} is still applied there' if readable
                else 'a row there has no readable amount')
        for pk, amount in rows:
            findings.append(_finding(
                'pending.orphan', 'pending', pk,
                f"pending {pk} applied {amount} to {gone} (no longer in the database); {left}. Restore "
                f"the missing record from a backup, unapply what is left, then delete the record in "
                f"WebClerk, which keeps the books in step.",
                have=amount, expect=Decimal(0), also=[(key.removesuffix('_id'), pk) for key, pk in target if pk in exists[key]]))
    return sorted(findings, key=lambda f: f['record_id'])


def check_cash(org_id=None) -> tuple[list, dict]:
    """Every customer and vendor with documents or cash: the in_step invariants."""
    from apps.accounts.services.ledger_balance import compute_org_summary, compute_vendor_summary
    Invoice = dj_apps.get_model('transactions', 'Invoice')
    Receipt = dj_apps.get_model('transactions', 'Receipt')
    Cash = dj_apps.get_model('transactions', 'Cash')

    def ids(qs, field):
        qs = qs.exclude(**{f'{field}__isnull': True})
        if org_id:
            qs = qs.filter(**{field: org_id})
        return set(qs.values_list(field, flat=True).distinct())

    findings = (check_cash_available(org_id) + check_refund_entries(org_id) + check_document_settlement(org_id)
                + check_ledger_rows(org_id) + check_ledger_is_its_documents(org_id) + check_cash_row_orgs(org_id) + check_stored_balances(org_id))
    if not org_id:
        findings += check_orphan_applications()
    customers = ids(Invoice.objects, 'customer_id') | ids(Cash.objects, 'customer_id')
    vendors = ids(Receipt.objects, 'vendor_id') | ids(Cash.objects, 'vendor_id')
    for side, org_ids, summarize in (('customer', customers, compute_org_summary),
                                     ('vendor', vendors, compute_vendor_summary)):
        for oid in sorted(org_ids):
            summary = summarize(oid)
            for mismatch in summary.mismatches or []:
                findings.append(_finding(f'cash.{side}', 'org', oid, f"{side} {oid}: {mismatch}"))
    return findings, {'customers': len(customers), 'vendors': len(vendors)}


def check_gl_inventory() -> tuple[list, dict]:
    """The GL's inventory is what the layers say (Bill, 2026-09-28/30: inventory values come from
    the layers): the inventory accounts' balance equals every posted movement at its layer's fixed
    cost, less what posted documents took short (open deficits, at the cost they opened at).
    A shortage filled while its document stood posted is in two journals: the document's holds it at
    the shortage's cost and the receipt's holds the difference. While only one of the two is posted
    (the receipt not yet journalized, or the document unjournalized) that part is expected to be out.
    Manual entries on those accounts are named, and what they alone explain is advice.
    Received-not-billed left on a receipt is the accrual for landed cost billed by someone else:
    reported, not a fault. Its account is the one the company profile gives the role received_not_billed."""
    from django.apps import apps as dj_apps
    from django.db.models import Q
    GlAccount = dj_apps.get_model('accounts', 'GlAccount')
    GlJournal = dj_apps.get_model('accounts', 'GlJournal')
    InventoryMovement = dj_apps.get_model('products', 'InventoryMovement')
    from apps.core.models import Pending
    from apps.core.models.pending import DEFICIT_PURPOSE
    accounts = list(GlAccount.objects.filter(used_for='inventory').values_list('ida', flat=True))
    gl = sum((_d(d) - _d(c) for d, c in GlJournal.objects.filter(account__in=accounts)
              .values_list('debit', 'credit')), Decimal('0'))
    layers = sum((_d(q) * _d((cost or {}).get('landed')) for q, cost in InventoryMovement.objects
                  .filter(dt_journaled__gt=0).values_list('quantity', 'inventory_layer__cost')), Decimal('0'))
    posted_lines = {('invoiceline', pk) for pk in dj_apps.get_model('transactions', 'InvoiceLine').objects
                    .filter(invoice__dt_journaled__gt=0).values_list('pk', flat=True)}
    posted_lines |= {('workorderline', pk) for pk in dj_apps.get_model('transactions', 'WorkOrderLine').objects
                     .filter(workorder__dt_journaled__gt=0).values_list('pk', flat=True)}
    short = Decimal('0')
    for deficit in Pending.objects.filter(purpose=DEFICIT_PURPOSE, dt_processed=0):
        ch = deficit.changes or {}
        if (ch.get('parent_model'), ch.get('parent_id')) in posted_lines:
            short += _d(deficit.incremental_remaining('deficit_qty')) * _d(ch.get('unit_cost'))
    # The fills that left the shortage's cost to its document (inventory_layers.left_to_the_document).
    fills = list(InventoryMovement.objects.filter(metadata__deficit_fill__short_posted=True)
                 .values_list('metadata__deficit_fill', 'dt_journaled'))
    takers = {p.pk: p.changes or {} for p in Pending.objects.filter(pk__in={fill['deficit_id'] for fill, _ in fills})}
    for fill, receipt_posted in fills:
        ch = takers.get(fill['deficit_id'], {})
        document_posted = (ch.get('parent_model'), ch.get('parent_id')) in posted_lines
        if bool(receipt_posted) != document_posted:
            cost = _d(fill['qty']) * _d(fill['unit_cost'])
            short += cost if document_posted else -cost
    expect = (layers - short).quantize(Decimal('0.01'))
    gl = gl.quantize(Decimal('0.01'))
    findings = []
    # What accounting typed on the inventory accounts (Bill, Q844) is theirs to set: named, and no fault. The reversal of
    # an entry carries its number, so one that was reversed is nothing.
    typed = defaultdict(Decimal)
    for source, d, c in GlJournal.objects.filter(account__in=accounts, source_model__in=('manual', 'manual_reversal')).values_list('source_id', 'debit', 'credit'):
        typed[source] += _d(d) - _d(c)
    typed = {source: value.quantize(Decimal('0.01')) for source, value in typed.items() if value}
    if gl != expect and typed:
        named = ', '.join(f'{ida} ({typed[source]:+})' for source, ida in GlJournal.objects.filter(
            source_model='manual', source_id__in=typed).order_by('source_id').values_list('source_id', 'ida').distinct())
        findings.append(_finding('gl.manual_inventory_entry', 'gl_journal', None,
                                 f'The inventory account is {gl} and the stock is worth {expect}: {gl - expect:+}. Manual inventory value '
                                 f'entries stand: {named}. When the stock is corrected, reverse the entry (Reverse Entry on its row).',
                                 field='inventory', have=gl, expect=expect))
    if gl != expect and gl - expect != sum(typed.values(), Decimal('0')):
        findings.append(_finding('gl.inventory_vs_layers', 'gl_journal', None,
                                 f'GL inventory {gl} differs from the posted layers {expect}',
                                 field='inventory', have=gl, expect=expect))
    # By the account's role, which is what journalize_receipt posts by (Bill, Q878), not by its number: a company that
    # renumbered its chart gets the same figure. A profile that maps no account to the role has posted no receipt.
    from apps.accounts.services.chart import mapped_account
    rnb = mapped_account('received_not_billed')
    accrual = sum((_d(d) - _d(c) for d, c in GlJournal.objects.filter(account=rnb)
                   .values_list('debit', 'credit')), Decimal('0')) if rnb else Decimal('0')
    return findings, {'gl_inventory': float(gl), 'posted_layers': float(expect),
                      'received_not_billed': float(accrual), 'received_not_billed_account': rnb}


#: Documents whose open lines carry a cost onward: into a receipt, a work order, an invoice.
COST_LINE_DOCUMENTS = ('purchase', 'order', 'quote', 'workorder')
#: Checks that list data for the users to fix and are no imbalance of the books. A ledger-sync left
#: open says only that a refresh was not confirmed; a figure that is wrong is its own finding.
ADVISORY = frozenset({'document.ended_but_moved', 'document.ended_but_standing', 'gl.manual_inventory_entry', 'line_cost_zero', 'package.invoice_missing', 'package.more_than_ordered', 'pending.ledger_sync'})


#: A check that raised: its area was not checked, so nothing in it is known to balance (never ADVISORY).
COULD_NOT_RUN = 'check.could_not_run'
#: One record a figure of which is no number: that record was not compared (never ADVISORY, never read as 0).
COULD_NOT_READ = 'check.could_not_read'
#: The areas check_balances runs, in order, as a reader names them.
AREAS = {'inventory': 'Stock', 'ended_documents': 'Documents that ended', 'line_costs': 'Costs on open lines',
         'pending': 'Recorded changes waiting', 'cash': 'Money: payments, documents, ledger and stored balances',
         'gl': 'General ledger', 'packages': 'Packages'}
#: Every kind of finding: the area that looks for it, what it compares in plain words, and one sentence of coaching:
#: what usually causes a difference and what a person does to put it right. Kept here, beside the checks, and read by
#: the Balance Check report (balance_report.py). A kind with no words here is still listed, under its code and with no
#: coaching; tests/test_balance_check_report.py holds this list to the kinds the checks write, and the readme to it.
#: "The server's keeper" is whoever runs manage.py commands for the company.
EXPLAINED = {
    'inventory.pending_journal': ('inventory', "Each stock figure of an item equals the stock changes recorded for it",
        "Usually a program or an import changed the figure without recording the change, or one change was applied twice: no entry "
        "of yours causes it, so report it with the item number before anyone counts the item again."),
    'inventory.available': ('inventory', "An item's available equals its on hand less its allocated",
        "Usually left by an import or an older version, since the figure is worked out each time stock moves: report it with "
        "the item number."),
    'inventory.layers': ('inventory', "An item's on hand (with its open shortages) equals what its cost layers hold",
        "Usually stock moved without its cost layer moving, in an import or a document ended by an older version: find the "
        "document in the item's history and report it, because an adjustment moves both sides and leaves the difference."),
    'inventory.layer_range': ('inventory', "No cost layer has had more go out than came in",
        "Usually an issue was recorded twice, or a receipt was reduced after its goods had gone out: open the item, find the "
        "receipt behind the layer and correct its quantity."),
    'inventory.deficit_stale': ('inventory', "No shortage is still open once the stock is back",
        "Usually stock came back by a path that did not fill the shortage (an import, or a receipt from an older version): "
        "report it with the item number before the item is received again."),
    'inventory.in_process': ('inventory', "An item's in process equals the parts its work orders hold",
        "Usually a work order was ended or removed while it held parts: open the item's work orders and complete the one "
        "holding them, or return its parts to stock."),
    'inventory.not_tracked_stock': ('inventory', "An item marked not tracked holds no stock",
        "Usually the item was marked not tracked while it still held stock: untick not tracked, bring its stock to zero with "
        "an inventory adjustment, then tick it again."),
    'inventory.commitments': ('inventory', "On quote, on order, on purchase and on work order equal what the open documents commit",
        "Usually a document was closed, removed or imported without giving its commitment back: the server's keeper runs "
        "manage.py rebuild_commitment_buckets, which sets the four figures from the open documents."),
    'inventory.receipt_without_layer': ('inventory', "Every receipt line that put stock on the shelf has its cost layer",
        "Usually a receipt from an import or an older version: reverse the receipt and enter it again, which makes the layer."),
    'document.ended_but_counted': ('ended_documents', "No void, canceled or deleted document still counts in a balance",
        "It ended before an ended document gave back what it did: set its status to planned and save, then set it back and "
        "save, and it gives back its goods and money and is worth nothing; or delete it."),
    'document.ended_but_moved': ('ended_documents', "No void, canceled or deleted document still holds goods it moved",
        "It ended before an ended document gave back its goods: set its status to planned and save, then set it back and "
        "save; or delete it."),
    'document.ended_but_standing': ('ended_documents', "No void, canceled or inactive document still stands posted",
        "It was ended while posted, which is now refused: set its status back to released (or have it made active), reverse "
        "or unjournalize it, then end it."),
    'line_cost_zero': ('line_costs', "No open line is at cost 0 while its item has a cost",
        "Usually the line was saved before the cost was filled in for you: set the cost on the line, or leave it if 0 is what "
        "it cost."),
    'pending.stuck': ('pending', "Every recorded stock or cash change has been applied",
        "Usually the server stopped, or the change met an error, between recording and applying: give the pending's number "
        "to the server's keeper, who finds the error in the server's log and applies it."),
    'pending.limbo': ('pending', "No cash application is marked processed without having been applied",
        "Left by an older version, and the amount counts on neither the payment nor the document: open both, and apply the "
        "payment again if the document is short of it."),
    'pending.ledger_sync': ('pending', "No ledger refresh is left unconfirmed",
        "Left open by an older version: the server's keeper runs manage.py rebuild_invoice_ledgers, which rebuilds the "
        "invoice's ledger, refreshes its customer's balance and closes it."),
    'cash.available': ('cash', "Each payment's available equals its amount less what is applied and refunded",
        "Usually an application or a refund was changed by an import or an older version without the payment following: "
        "report it with the payment number; the applications listed on the payment are the true figure."),
    'cash.overspent': ('cash', "No payment has more applied than it holds",
        "Usually two people applied the same payment at once, or its amount was lowered after it was applied: open the "
        "payment and unapply the excess, or raise the amount to what was really paid."),
    'cash.refund_not_posted': ('cash', "Every refund on a posted payment has its journal entry",
        "The refund was recorded after the payment was journalized: unjournalize the payment and journalize it again, which "
        "posts the refund with it."),
    'cash.customer': ('cash', "Each customer's invoices, payments and ledger agree with one another",
        "Usually follows from another difference on the same customer listed here: put that one right first, then have the "
        "server's keeper run manage.py reconcile_financials for the customer."),
    'cash.vendor': ('cash', "Each vendor's receipts, payments and ledger agree with one another",
        "Usually follows from another difference on the same vendor listed here: put that one right first, then have the "
        "server's keeper run manage.py reconcile_financials for the vendor."),
    'invoice.received': ('cash', "Each invoice's received equals the payments applied to it",
        "Usually an application was changed without the invoice following (an import or an older version): open the invoice, "
        "unapply and apply the payment again, and it is set from its applications."),
    'invoice.adjusted': ('cash', "Each invoice's adjusted equals the discounts and write-offs applied to it",
        "Usually an adjustment was changed without the invoice following: open the invoice, take the adjustment off and "
        "apply it again."),
    'invoice.balance': ('cash', "Each invoice's balance equals its total less received and adjusted",
        "Usually the total changed after money was applied, in an import or an older version: open the invoice and save it, "
        "and if the balance stays wrong, unapply and apply its payment again."),
    'receipt.paid': ('cash', "Each receipt's paid equals the payments applied to it",
        "Usually an application was changed without the receipt following: open the receipt, unapply and apply the payment "
        "again."),
    'receipt.balance': ('cash', "Each receipt's balance equals its total less paid",
        "Usually the total changed after it was paid, in an import or an older version: open the receipt and save it, and "
        "if the balance stays wrong, unapply and apply its payment again."),
    'ledger.terms': ('cash', "Every invoice and receipt has terms that can be read",
        "The document names terms that are no active Term, or names none while the company profile has no default "
        "(config.receivables.default_term): set its terms to an active one."),
    'ledger.rows': ('cash', "Each invoice and receipt has the ledger rows its terms call for",
        "Usually the terms or the total changed after the rows were made, or a row was removed: the server's keeper runs "
        "manage.py rebuild_invoice_ledgers (rebuild_payable_ledgers --apply for a receipt), which makes the rows again."),
    'ledger.sum': ('cash', "Each document's ledger rows add up to its balance",
        "Usually a payment was applied or taken off without the rows following: the server's keeper runs manage.py "
        "rebuild_invoice_ledgers (rebuild_payable_ledgers --apply for a receipt), which makes the rows from the document."),
    'ledger.account': ('cash', "Each customer's and vendor's ledger equals their unpaid documents less their payments not yet applied",
        "Usually a row was left behind by a document that changed hands, ended or was removed: the server's keeper runs "
        "manage.py rebuild_invoice_ledgers (and rebuild_payable_ledgers --apply), which makes each row again from its record."),
    'ledger.no_record': ('cash', "No ledger row stands for a record that is gone",
        "The invoice, receipt or payment was removed and its row stayed: the server's keeper runs manage.py "
        "rebuild_invoice_ledgers, which removes the row."),
    'ledger.cash_org': ('cash', "A payment that names no customer is on its invoice's customer's account",
        "The invoice changed customer and its payment did not follow: the server's keeper runs manage.py "
        "rebuild_invoice_ledgers, which makes the row again from the payment."),
    'org.stored_due': ('cash', "Each customer's and vendor's stored balances equal their records",
        "Usually a document or payment changed without the stored figures being refreshed: the server's keeper runs "
        "manage.py reconcile_financials for the customer or vendor, which brings them into step."),
    'pending.orphan': ('cash', "No money is applied to a payment or document that is gone",
        "A record was removed outside WebClerk while money was applied to it: restore it from a backup, unapply what is "
        "left, then delete it in WebClerk, which keeps the books in step."),
    'gl.inventory_vs_layers': ('gl', "The inventory accounts equal the posted stock at its cost",
        "Usually a document whose shortage was filled before the fix of 2026-12-29, or a line posted at a cost its layer "
        "does not hold: unjournalize that document and journalize it once more, and it posts what it should."),
    'gl.manual_inventory_entry': ('gl', "No manual entry on the inventory accounts stands against the stock",
        "A manual inventory value entry explains the difference, as accounting meant when typing it: when the stock is "
        "corrected, reverse the entry (Reverse Entry on its row)."),
    'package.order_missing': ('packages', "Every package names an order that is there",
        "The order was removed while its package held goods: void the package, or set its order to the one the goods "
        "belong to."),
    'package.invoice_missing': ('packages', "Every package that names an invoice names one that is there",
        "The invoice was removed after the package was invoiced: clear the invoice on the package, or invoice the order "
        "again."),
    'package.invoiced_beyond_order': ('packages', "No order line has more invoiced than was ordered",
        "More was packed and invoiced than the line ordered: raise the quantity on the order line to what was shipped, or "
        "credit the excess."),
    'package.more_than_ordered': ('packages', "No order line has more in packages than was ordered",
        "That is right when goods were credited and packed again; otherwise void the package that repeats them."),
    COULD_NOT_READ: (None, "Every figure the checks read is a number",
        "A record holds something that is no number where a figure belongs, usually from an import or an edit of the "
        "stored JSON: open the record named, correct the value shown, and run the check again."),
    COULD_NOT_RUN: (None, "Every check ran",
        "A check met an error and stopped, so what it covers is not known to balance: give the error shown to the "
        "server's keeper, and run the check again once it is fixed."),
}


def check_ended_documents(org_id=None) -> tuple[list, dict]:
    """Documents that have ended and stand in the GL, or have goods in on a receipt (services/reversal.py), and those that ended
    before an ended one gave back what it did, and still hold it (services/ended.py). With ``org_id``, those of that customer
    or vendor."""
    def of_the_org(row):
        return not org_id or int(org_id) in (getattr(row, 'customer_id', None), getattr(row, 'vendor_id', None))

    from apps.transactions.services.ended import still_counted
    from apps.transactions.services.reversal import ended_but_standing
    from apps.transactions.services.validate_status import NEGATING, word
    findings = [_finding('document.ended_but_standing', row._meta.model_name, row.pk,
                         f"{row._meta.model_name} {row.ida or row.pk} {said}, but it still stands. {back} first. {why}", ida=row.ida, field=field)
                for row, why in ended_but_standing() if of_the_org(row)
                for said, back, field in [(f'is {row.status}', 'Set its status back to released', 'status') if word(row.status) in NEGATING
                                          else ('is not active, so no window opens it', 'Have whoever keeps the database set is_active on it', 'is_active')]]
    for found in still_counted():
        row, kind = found['document'], found['document']._meta.model_name
        if not of_the_org(row):
            continue
        findings.append(_finding(
            'document.ended_but_counted' if found['have'] else 'document.ended_but_moved', kind, row.pk,
            f"{kind} {row.ida or row.pk} is {row.status} and not journalized, but it still counts: {found['what']}. Set its status to "
            f"planned and save, then set it back to {word(row.status)} and save: then it gives back what it did and is worth nothing. Or delete it.",
            ida=row.ida, field='status', have=found['have'], expect=0))
    return findings, {'found': len(findings)}


def check_line_costs(item_id=None) -> tuple[list, dict]:
    """Open lines stored at unit cost 0 on items whose own cost is not 0. Open: the line is not
    complete and its document is neither complete nor canceled. A count or adjust line that found no
    stock is not one: what it took out is valued from the layers it left, so its save gives it no cost
    (WorkOrderLine._cost_correction)."""
    from apps.core.constants.model_registry import get_model
    from apps.core.services.save_line_processing import LINE_MODEL_MAP
    from apps.products.services.price_resolver import resolve_cost
    from apps.transactions.models.base_line_model import line_item_id
    from apps.transactions.services.close_transaction import CLOSED_STATUSES
    from apps.transactions.services.line_door import is_correction
    findings, costs, lines_read = [], {}, 0
    for doc_key in COST_LINE_DOCUMENTS:
        name, fk = LINE_MODEL_MAP[doc_key]
        lines = get_model(name.lower()).objects.exclude(**{f'{fk}__status__in': CLOSED_STATUSES}).select_related(fk)
        if item_id:
            lines = lines.filter(item_fk_id=item_id)
        for line in lines.order_by(f'{fk}_id', 'line_number', 'pk').iterator():
            lines_read += 1
            quantity = line.quantity if isinstance(line.quantity, dict) else {}
            unit = (line.cost if isinstance(line.cost, dict) else {}).get('unit')
            of = line.item_fk_id or line_item_id(line)
            if not of or quantity.get('is_complete') or _d(unit) != 0:
                continue
            if is_correction(line) and not line.found_qty:
                continue
            if of not in costs:
                costs[of] = _d(resolve_cost(of).unit)
            if costs[of] == 0:
                continue
            document = getattr(line, fk)
            named = (line.item if isinstance(line.item, dict) else {}).get('ida_item') or f'item {of}'
            findings.append(_finding(
                'line_cost_zero', f'{doc_key}_line', line.pk,
                f'{doc_key} {document.ida or document.pk} line {line.line_number or line.pk}: unit cost is 0, '
                f'and {named} costs {costs[of]:g}. A line at 0 values what it receives or builds at nothing. '
                f'Set the cost on the line, or leave it if 0 is what it cost.',
                ida=document.ida, field='cost.unit', have=0, expect=costs[of], also=[(doc_key, document.pk), ('item', of)]))
    return findings, {'lines': lines_read, 'items_costed': len(costs)}


def check_packages(item_id=None, org_id=None) -> tuple[list, dict]:
    """A package that holds goods names an order that is there, and an invoice that is there or 0; and no
    order line has more in packages than was ordered (transactions/services/fulfillment/packages.py). More in
    packages alone is advice: goods credited and packed again are in two packages. It is a fault of the books
    when more was invoiced than ordered too. A void package holds nothing, and its order may since have been
    deleted."""
    from apps.transactions.services.fulfillment.packages import items_of, quantities_in, standing
    packages = list(standing(**({'customer_id': org_id} if org_id else {})))
    if item_id:
        packages = [p for p in packages if any(row.get('item_id') == item_id for row in items_of(p))]
    findings = []
    Order, Invoice, OrderLine, InvoiceLine = (
        dj_apps.get_model('transactions', name) for name in ('Order', 'Invoice', 'OrderLine', 'InvoiceLine'))
    for model, column, check in ((Order, 'order_id', 'package.order_missing'), (Invoice, 'invoice_id', 'package.invoice_missing')):
        named = {getattr(p, column) for p in packages if column == 'order_id' or p.invoice_id}
        there = set(model.objects.filter(pk__in=named).values_list('pk', flat=True))
        findings += [_finding(check, 'package', p.pk, f'package {p.ida} is of {model._meta.model_name} '
                              f'{getattr(p, column)}, which is not there', ida=p.ida, field=column,
                              also=[(m, pk) for m, pk in (('order', p.order_id), ('invoice', p.invoice_id)) if f'{m}_id' != column])
                     for p in packages if getattr(p, column) in named - there]
    packed = quantities_in(packages)
    for line in OrderLine.objects.filter(pk__in=packed).order_by('pk'):
        try:
            ordered, in_packages = _d((line.quantity or {}).get('active')), _d(packed[line.pk])
            if in_packages <= ordered + TOLERANCE:
                continue
            invoiced = sum((_d((q or {}).get('active')) for q in InvoiceLine.objects.filter(
                parent_line_id=line.pk, refs__source__has_key='order_line_id').values_list('quantity', flat=True)), Decimal('0'))
        except Unreadable as e:
            findings.append(_unread('order_line', line.pk, e))
            continue
        over = invoiced > ordered + TOLERANCE
        findings.append(_finding(
            'package.invoiced_beyond_order' if over else 'package.more_than_ordered', 'order_line', line.pk,
            f'order line {line.pk} (order {line.order_id}) has {_quantity(in_packages)} in packages and {_quantity(ordered)} ordered'
            + (f', and {_quantity(invoiced)} invoiced' if over else '. That is right when goods were credited and packed again.'),
            field='quantity.active', have=invoiced if over else in_packages, expect=ordered, also=[('order', line.order_id)]))
    return findings, {'packages': len(packages), 'order_lines': len(packed)}


def check_balances(scope=('inventory', 'cash', 'pending', 'gl', 'packages'), item_id=None, org_id=None,
                   stuck_minutes=STUCK_MINUTES) -> dict:
    """The one entry point. Returns ``{balanced, findings, counts, checked, dt_checked, narrowed_to, ran_whole, not_run}``.

    ``item_id`` or ``org_id`` narrows the areas that can be read for one item or one customer or vendor. ``ran_whole``
    names the areas that were asked for and ran over everything all the same; ``not_run`` those left out. A reader of
    a narrowed answer is told both (the command prints them).

    ``balanced`` is True only when no check of the books found anything (an ADVISORY finding is
    data for the users to fix, listed and counted, and no imbalance). ``counts`` groups findings
    by check, so a reader sees at a glance which axis drifted.
    """
    import logging
    from django.conf import settings
    from django.db import transaction
    findings, checked = [], {}

    def run(area, check, *args):
        """One area. A check that raises is a finding of its own, so the answer is never "balanced" over an area
        nobody looked at; the others still run (in a transaction of its own: a failed query spoils only itself)."""
        try:
            with transaction.atomic():
                found, counted = check(*args)
        except Exception as e:  # noqa: BLE001: whatever stopped it, the reader is told
            logging.getLogger(__name__).exception('balance check: %s could not run', area)
            found, counted = [_finding(COULD_NOT_RUN, area, None, f'The check of "{AREAS[area]}" could not run '
                                       f'({type(e).__name__}: {e}), so nothing it covers is known to balance.')], {'could_not_run': True}
        findings.extend(found)
        checked[area] = counted

    # Which areas a narrowing reaches. One it does not reach is run whole and named in ``ran_whole``; one that cannot
    # be read for a single item is left out and named in ``not_run``. A narrowed answer never stands for the rest.
    by_item, by_org = {'inventory', 'line_costs', 'pending', 'packages'}, {'ended_documents', 'cash', 'packages'}
    ran_whole, not_run = [], []

    def area(name, check, *args):
        if item_id and name not in by_item:
            not_run.append(name)
            return
        if org_id and name not in by_org:
            ran_whole.append(name)
        run(name, check, *args)

    if 'inventory' in scope:
        area('inventory', check_inventory, item_id)
    # Documents that ended are a matter of stock, of money and of the GL: any of the three runs it, once.
    if {'inventory', 'cash', 'gl'} & set(scope):
        area('ended_documents', check_ended_documents, org_id)
    if 'inventory' in scope:
        area('line_costs', check_line_costs, item_id)
    if 'pending' in scope:
        area('pending', check_pendings, stuck_minutes, item_id)
    if 'cash' in scope:
        area('cash', check_cash, org_id)
    if 'gl' in scope:
        area('gl', check_gl_inventory)
    if 'packages' in scope:
        area('packages', check_packages, item_id, org_id)

    counts = defaultdict(int)
    for f in findings:
        counts[f['check']] += 1
    return {
        'balanced': not [f for f in findings if f['check'] not in ADVISORY],
        'database': str(settings.DATABASES['default'].get('NAME') or ''),
        'dt_checked': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        'scope': list(scope),
        'narrowed_to': {k: v for k, v in (('item_id', item_id), ('org_id', org_id)) if v},
        'ran_whole': ran_whole,
        'not_run': not_run,
        'checked': checked,
        'counts': dict(counts),
        'findings': findings,
    }


def _event_scope(pending) -> tuple[str, dict]:
    """What one Pending touched: an item, or the customer/vendor whose cash moved."""
    if pending.model_name == 'item':
        return 'inventory', {'item_id': int(pending.record_id)} if str(pending.record_id or '').isdigit() else {}
    changes = pending.changes if isinstance(pending.changes, dict) else {}
    Cash = dj_apps.get_model('transactions', 'Cash')
    cash = Cash.objects.filter(pk=changes.get('cash_id')).first()
    if cash is None:
        return 'cash', {}
    side = 'vendor' if pending.purpose == 'cash-application-receipt' else 'customer'
    org_id = getattr(cash, f'{side}_id', None)
    return 'cash', {'org_id': org_id} if org_id else {}


def _write_event(pending, applied: bool, event: str) -> None:
    import json
    from django.conf import settings
    record = {
        'dt': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ'),
        'event': event,
        'pending_id': pending.pk,
        'purpose': pending.purpose,
        'model': pending.model_name,
        'record_id': pending.record_id,
        'name': pending.name,
        'changes': pending.changes if isinstance(pending.changes, dict) else _pending_data(pending),
        'applied': applied,
    }
    if applied:
        area, target = _event_scope(pending)
        if area == 'inventory' and target:
            findings, _ = check_inventory(target['item_id'])
        elif area == 'cash':
            cash_id = (pending.changes or {}).get('cash_id') if isinstance(pending.changes, dict) else None
            # The org check already includes the org's cash; a cash with no party is
            # checked on its own (wc_demo 58–60 had none, so nothing ever looked).
            Cash = dj_apps.get_model('transactions', 'Cash')
            if target:
                findings = check_cash(target['org_id'])[0]
            elif cash_id and Cash.objects.filter(pk=cash_id).exists():
                findings = check_cash_available(cash_id=cash_id)
            else:                                     # the cash is gone: say so, never "balanced"
                findings = [_finding('event.unscoped', pending.model_name, pending.record_id,
                                     f"pending {pending.pk}: cash {cash_id} not found")]
        else:
            findings = [_finding('event.unscoped', pending.model_name, pending.record_id,
                                 f"pending {pending.pk}: cannot tell which item or party it moved")]
        record.update(scope={area: target}, balanced=not findings, findings=findings[:10])
    path = settings.BALANCE_EVENT_LOG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'a') as fh:
        fh.write(json.dumps(record, default=str) + '\n')


def log_balance_event(pending, applied: bool, event: str = 'apply') -> None:
    """One line per cash or inventory event: what moved, and whether it still balances.

    Bill, 2026-09-21: *"Especially while we are testing, should we have a running log of
    every cash and inventory event and if it is properly balanced?"* The check runs
    after the commit, so it sees what the next reader sees; it is scoped to the item or
    party the event touched, so the first unbalanced line names the event that broke it.
    A Pending that did not apply is logged too (``applied: false``) — it is the start of a
    stuck one. Never raises: a log must not stop a sale.
    """
    from django.conf import settings
    from django.db import transaction
    if not getattr(settings, 'BALANCE_EVENT_LOG', False):
        return

    def write():
        try:
            _write_event(pending, applied, event)
        except Exception:
            import logging
            logging.getLogger(__name__).warning('balance event log failed for pending %s',
                                                pending.pk, exc_info=True)

    transaction.on_commit(write)
