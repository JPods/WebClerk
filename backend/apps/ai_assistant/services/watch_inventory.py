"""
Alice Inventory Watchdog — Detect over/understock and velocity anomalies.

Scans for:
1. Items below min (reorder point) — understock
2. Items above max — overstock
3. Items with negative on_hand — data error
4. Dead stock (on_hand > 0, no sales in 90+ days)
5. Quantity mismatches (available != on_hand - allocated)
6. Stocked items with no count to check

The one place stock thresholds are checked: a nightly batch scan for
accumulated drift and items never given thresholds. (The per-event
alerts in the old InventoryEventEmitter never fired and were removed
with it, 2026-10-28.)

Every item is read, inactive ones too: goods on a shelf are there whatever the item's flag says.
Creates AliceObservation records (watch_report) for anything requiring attention.

Called by: inventory_watchdog_task (Celery, nightly)
"""
from __future__ import annotations

from django.db.models import Max
from django.utils import timezone

from apps.ai_assistant.services.watch_report import BATCH, observe, observe_all, run_checks, this_week


def run_inventory_watchdog() -> dict:
    """Run all inventory checks. Returns summary of findings."""
    return run_checks('inventory', {
        'understock': check_understock,
        'overstock': check_overstock,
        'negative_on_hand': check_negative_on_hand,
        'quantity_mismatch': check_quantity_mismatch,
        'dead_stock': check_dead_stock,
        'uncounted': check_uncounted,
    })


def _items():
    """Every item, read in batches."""
    from apps.products.models import Item
    return (Item.objects.order_by('pk')
            .only('id', 'ida', 'quantity', 'name', 'flags', 'is_active', 'velocity_category', 'dt_created')
            .iterator(chunk_size=BATCH))


def _leaf(item, key) -> float:
    return float((item.quantity or {}).get(key) or 0)


def _name(item) -> str:
    return f"{item.ida}{'' if item.is_active else ' (inactive)'}"


def check_understock() -> dict:
    """Items where on_hand < min (reorder point). No count on a stocked item reads as none on hand."""
    checked, found = 0, []
    for item in _items():
        on_hand, low = _leaf(item, 'on_hand'), _leaf(item, 'min')
        checked += 1
        if low > 0 and on_hand < low:
            found.append(dict(
                category='alert', model_name='item', record_id=item.id, priority=1,
                dedup_key=f"understock_{item.id}",
                message=f"Item {_name(item)} below reorder point: {on_hand:g} on hand, min={low:g} "
                        f"(short {low - on_hand:g})",
                detail=f"Item: {item.name or item.ida}. Consider placing a purchase order."))
    return {'items_checked': checked, 'understock_count': len(found),
            'observations': observe_all(found, 'understock', '{n} items are below their reorder point')}


def check_overstock() -> dict:
    """Items where on_hand > max."""
    checked, found = 0, []
    for item in _items():
        on_hand, high = _leaf(item, 'on_hand'), _leaf(item, 'max')
        checked += 1
        if high > 0 and on_hand > high:
            found.append(dict(
                category='alert', model_name='item', record_id=item.id, priority=0,
                dedup_key=f"overstock_{item.id}",
                message=f"Item {_name(item)} above max stock: {on_hand:g} on hand, max={high:g} "
                        f"(excess {on_hand - high:g})",
                detail=f"Item: {item.name or item.ida}. Excess inventory ties up capital. "
                       f"Consider promotions or returns to vendor."))
    return {'items_checked': checked, 'overstock_count': len(found),
            'observations': observe_all(found, 'overstock', '{n} items are above their max stock')}


def _one_report(lines, **report) -> int:
    """One report naming every item, this week's."""
    if not lines:
        return 0
    key = report.pop('key')
    return int(observe(model_name='item', dedup_key=f'{key}_{this_week()}',
                       detail='\n'.join([report.pop('lead'), *(f'  {line}' for line in lines)]), **report))


def check_negative_on_hand() -> dict:
    """Items with negative on_hand — indicates data error."""
    checked, lines = 0, []
    for item in _items():
        checked += 1
        if _leaf(item, 'on_hand') < 0:
            lines.append(f"{_name(item)}: on_hand={_leaf(item, 'on_hand'):g}")
    return {'items_checked': checked, 'negative_count': len(lines), 'observations': _one_report(
        lines, key='negative_on_hand', category='anomaly', priority=2,
        message=f"{len(lines)} items have negative on_hand quantities",
        lead='Negative on_hand indicates overselling or data entry error.')}


def check_quantity_mismatch() -> dict:
    """Stored available against the one formula (available_from_quantity)."""
    from apps.products.services.inventory.inventory_available import available_from_quantity
    checked, lines = 0, []
    for item in _items():
        expected = available_from_quantity(item.quantity)
        if expected is None:
            continue                                    # nothing to check it by: check_uncounted says so
        checked += 1
        stored = (item.quantity or {}).get('available')
        if stored is None or abs(float(stored) - expected) > 0.001:
            lines.append(f"{_name(item)}: avail={stored} expected={expected:g} "
                         f"(on_hand={_leaf(item, 'on_hand'):g} - alloc={_leaf(item, 'allocated'):g})")
    return {'items_checked': checked, 'mismatch_count': len(lines), 'observations': _one_report(
        lines, key='qty_mismatch', category='anomaly', priority=1,
        message=f"{len(lines)} items have quantity calculation mismatches",
        lead='available should equal on_hand - allocated.')}


def check_uncounted() -> dict:
    """Stocked items with no on_hand or no allocated figure: the other checks cannot read them.
    An item that holds no stock (not tracked) needs none."""
    lines, not_tracked = [], 0
    for item in _items():
        missing = [k for k in ('on_hand', 'allocated') if (item.quantity or {}).get(k) is None]
        if missing and item.is_not_tracked:
            not_tracked += 1
        elif missing:
            lines.append(f"{_name(item)}: no {' or '.join(missing)}")
    return {'uncounted': len(lines), 'not_tracked': not_tracked, 'observations': _one_report(
        lines, key='uncounted', category='anomaly', priority=0,
        message=f"{len(lines)} stocked items carry no on_hand or allocated figure",
        lead='Their stock cannot be checked. Count them, or mark them not tracked.')}


def _last_sales() -> dict:
    """{item_id: when it last sold, UTC epoch ms}, from the invoices. This read a figure in the item's
    stats that nothing writes, so no item was ever dead stock."""
    from apps.accounts.services.ledger_balance import _sale_dt_ms
    from apps.transactions.models import Invoice, InvoiceLine
    sold = {}
    lines = (InvoiceLine.objects.exclude(invoice__status='canceled').filter(quantity__active__gt=0).order_by()
             .values('item_fk_id', 'item__item_id', 'invoice_id').annotate(_=Max('pk')))
    when = {inv.pk: _sale_dt_ms(inv) for inv in
            Invoice.objects.only('pk', 'dt_approved', 'dt_created').iterator(chunk_size=BATCH)}
    for line in lines.iterator(chunk_size=BATCH):
        item_id = line['item_fk_id'] or line['item__item_id']
        if item_id:
            sold[int(item_id)] = max(sold.get(int(item_id), 0), when.get(line['invoice_id'], 0))
    return sold


def check_dead_stock() -> dict:
    """Items with on_hand > 0 and no sale in 90+ days: tagged dead-capital by the margin tracker, last
    sold before then, or never sold and here longer than that."""
    now_ms = int(timezone.now().timestamp() * 1000)
    day = 86400000
    cutoff = now_ms - 90 * day
    sold = _last_sales()
    checked, tagged, newly, never, lines = 0, 0, 0, 0, []
    for item in _items():
        on_hand = _leaf(item, 'on_hand')
        if on_hand <= 0:
            continue
        checked += 1
        last = sold.get(item.pk)
        if item.velocity_category == 'dead-capital':
            tagged += 1
            why = 'tagged dead-capital'
        elif last and last < cutoff:
            newly += 1
            why = f'{(now_ms - last) // day} days since last sale'
        elif not last and (item.dt_created or 0) < cutoff:
            never += 1
            why = 'never sold'
        else:
            continue
        lines.append(f"{_name(item)}: {on_hand:g} on hand, {why}")
    return {'items_checked': checked, 'dead_tagged': tagged, 'dead_new': newly, 'never_sold': never,
            'observations': _one_report(
                lines, key='dead_stock', category='alert', priority=0,
                message=f"{len(lines)} items are dead stock (on hand, no sales 90+ days)",
                lead=f"Tagged dead-capital: {tagged}. Last sold 90+ days ago: {newly}. Never sold: {never}.")}
