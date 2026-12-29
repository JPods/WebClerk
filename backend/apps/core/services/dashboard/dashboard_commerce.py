"""Commerce Dashboard aggregate queries.

Five actions matching the CommerceDashboard.tsx tabs:
  get_sales_dashboard      — orders/invoices/quotes counts+totals, margin summary
  get_purchasing_dashboard  — POs/WOs by status, receipts, stale PO list
  get_inventory_summary     — item counts, low stock, value
  get_velocity_report       — margin velocity distribution
  get_accounting_dashboard  — AR/AP aging, cash summary
"""
import logging
from decimal import Decimal
from django.utils import timezone
from django.db.models import Avg, Count, F, Q, Sum, Value
from django.db.models.functions import Coalesce

logger = logging.getLogger(__name__)


def _margin_distribution(line_details):
    """Split line details into 4 equal-width margin buckets derived from the data.

    Args:
        line_details: list of (margin_pct, sell, cost, tax, commission) tuples

    Returns:
        {
            'buckets': [
                {
                    'label': '0–25%', 'min': 0, 'max': 25,
                    'count': 3, 'revenue': 450.00, 'cost': 380.00,
                    'margin': 70.00, 'tax': 31.50, 'commission': 22.50,
                    'margin_pct': 15.6
                },
                ...
            ],
            'min': 0.0, 'max': 100.0, 'total': 15,
            'totals': {
                'revenue': 5000.00, 'cost': 3200.00, 'margin': 1800.00,
                'tax': 350.00, 'commission': 250.00
            }
        }
    """
    if not line_details:
        return {'buckets': [], 'min': 0, 'max': 0, 'total': 0, 'totals': {}}

    pcts = [d[0] for d in line_details]
    lo = min(pcts)
    hi = max(pcts)

    # Avoid zero-width range
    if hi - lo < 1:
        lo = lo - 1
        hi = hi + 1

    span = hi - lo
    step = span / 4

    buckets = []
    grand = {'revenue': 0, 'cost': 0, 'margin': 0, 'tax': 0, 'commission': 0}

    for i in range(4):
        bmin = round(lo + i * step, 1)
        bmax = round(lo + (i + 1) * step, 1)
        b = {'label': f'{bmin:.0f}–{bmax:.0f}%', 'min': bmin, 'max': bmax,
             'count': 0, 'revenue': 0, 'cost': 0, 'margin': 0, 'tax': 0, 'commission': 0}

        for pct, sell, cost, tax, comm in line_details:
            if (bmin <= pct < bmax) or (i == 3 and pct == bmax):
                b['count'] += 1
                b['revenue'] += sell
                b['cost'] += cost
                b['margin'] += sell - cost
                b['tax'] += tax
                b['commission'] += comm

        # Round and compute bucket margin %
        for k in ('revenue', 'cost', 'margin', 'tax', 'commission'):
            b[k] = round(b[k], 2)
            grand[k] += b[k]
        b['margin_pct'] = round((b['margin'] / b['revenue'] * 100) if b['revenue'] else 0, 1)
        buckets.append(b)

    for k in grand:
        grand[k] = round(grand[k], 2)

    return {
        'buckets': buckets,
        'min': round(lo, 1),
        'max': round(hi, 1),
        'total': len(line_details),
        'totals': grand,
    }


def _cutoff_ms(period_days):
    now_ms = int(timezone.now().timestamp() * 1000)
    return now_ms - (period_days * 86400 * 1000)


def _base_filters(params):
    """Build Q filters from optional customer_id, vendor_id, salesperson_id, rep_id."""
    q = Q()
    if params.get('customer_id'):
        q &= Q(customer_id=params['customer_id'])
    if params.get('vendor_id'):
        q &= Q(vendor_id=params['vendor_id'])
    return q


def _held_counts(params, *kinds, **narrow):
    """The planned and no-journal documents of a tab, of any date: an old plan is the one that is forgotten."""
    from apps.core.services.dashboard.held_counts import held_counts
    from apps.core.services.door import acting_actor
    actor = acting_actor()
    asked = {key: params[key] for key in narrow if params.get(key)}
    return [count for kind in kinds for count in held_counts(
        actor, [kind], {k: v for k, v in asked.items() if kind in narrow[k]})] if actor else []


def get_sales_dashboard(params):
    from apps.transactions.models import Order, Invoice, Quote

    period = params.get('period_days', 30)
    cutoff = _cutoff_ms(period)
    base_q = _base_filters(params) & Q(dt_created__gte=cutoff)

    from common.json_lookups import totals_total
    orders = Order.objects.filter(base_q).annotate(_total=totals_total()).aggregate(
        count=Count('id'), total=Sum('_total'))
    invoices = Invoice.objects.filter(base_q).annotate(_total=totals_total()).aggregate(
        count=Count('id'), total=Sum('_total'))
    quotes = Quote.objects.filter(base_q).annotate(_total=totals_total()).aggregate(
        count=Count('id'), total=Sum('_total'))

    # Margin from invoice lines — iterate and compute from price/cost JSON
    from apps.transactions.models import InvoiceLine
    lines_q = Q(invoice__dt_created__gte=cutoff)
    if params.get('customer_id'):
        lines_q &= Q(invoice__customer_id=params['customer_id'])
    margin_floor = params.get('margin_floor', 20)
    above = 0
    below = 0
    line_details = []  # (margin_pct, sell, cost, tax, commission)

    for line in InvoiceLine.objects.filter(lines_q).iterator(chunk_size=200):
        price_d = line.price if isinstance(line.price, dict) else {}
        cost_d = line.cost if isinstance(line.cost, dict) else {}
        tax_d = line.tax if isinstance(line.tax, dict) else {}
        comm_d = line.commission if isinstance(line.commission, dict) else {}
        qty_d = line.quantity if isinstance(line.quantity, dict) else {}

        line_totals = line.totals if isinstance(line.totals, dict) else {}
        sell = line_totals.get('amount') or 0
        cost = line_totals.get('cost') or 0
        tax = line_totals.get('tax') or 0
        commission = comm_d.get('amount') or comm_d.get('total') or 0

        if sell and cost:
            try:
                s, c = float(sell), float(cost)
                t = float(tax) if tax else 0
                cm = float(commission) if commission else 0
                if s > 0:
                    pct = ((s - c) / s) * 100
                    line_details.append((pct, s, c, t, cm))
                    if pct >= margin_floor:
                        above += 1
                    else:
                        below += 1
            except (ValueError, TypeError):
                pass

    margin_pcts = [d[0] for d in line_details]
    avg_pct = sum(margin_pcts) / len(margin_pcts) if margin_pcts else 0

    # 4-bucket margin distribution — scale derived from actual data
    distribution = _margin_distribution(line_details)

    return {
        'held_counts': _held_counts(params, 'quote', 'order', 'invoice', customer_id=('quote', 'order', 'invoice')),
        'transactions': {
            'orders': {'count': orders['count'] or 0, 'total': float(orders['total'] or 0)},
            'invoices': {'count': invoices['count'] or 0, 'total': float(invoices['total'] or 0)},
            'quotes': {'count': quotes['count'] or 0, 'total': float(quotes['total'] or 0)},
        },
        'margin': {
            'avg_pct': round(avg_pct, 1),
            'above_count': above,
            'below_count': below,
            'floor': margin_floor,
            'distribution': distribution,
        },
    }


def get_purchasing_dashboard(params):
    from apps.transactions.models import Purchase, Receipt, WorkOrder
    from apps.transactions.services.validate_status import open_documents

    period = params.get('period_days', 30)
    cutoff = _cutoff_ms(period)
    base_q = Q(dt_created__gte=cutoff)
    if params.get('vendor_id'):
        base_q &= Q(vendor_id=params['vendor_id'])

    purchases = Purchase.objects.filter(base_q)
    workorders = WorkOrder.objects.filter(dt_created__gte=cutoff)

    # Stale: made over 30 days ago, still open, and goods still to come (the lines' own figure).
    stale = Purchase.objects.filter(open_documents('purchase'), dt_created__lt=_cutoff_ms(30),
                                    lines__quantity__remaining__gt=0).distinct()
    if params.get('vendor_id'):
        stale = stale.filter(vendor_id=params['vendor_id'])
    now_ms = int(timezone.now().timestamp() * 1000)
    stale_list = [{
        'po_id': s['id'], 'ida': s['ida'], 'status': s['status'],
        'days_open': (now_ms - s['dt_created']) // 86400000,
    } for s in stale.order_by('dt_created').values('id', 'ida', 'status', 'dt_created')[:20]]

    return {
        'held_counts': _held_counts(params, 'purchase', 'receipt', 'workorder', vendor_id=('purchase', 'receipt')),
        'purchase_orders': {'total': purchases.count(), 'by_status': _by_status(purchases)},
        'workorders': {'total': workorders.count(), 'by_status': _by_status(workorders)},
        'receipts': {'count': Receipt.objects.filter(base_q).count()},
        'stale_pos': stale_list,
        'stale_count': stale.count(),
    }


def _by_status(rows):
    """[{status, count}] of the statuses these records hold, most first: the records say what the
    statuses are, so none is left out and none is named that no record can have."""
    return list(rows.order_by().annotate(held=Coalesce('status', Value(''))).values('held')
                .annotate(status=F('held'), count=Count('id')).values('status', 'count').order_by('-count', 'status'))


def get_inventory_summary(params):
    from apps.products.models import Item

    items = Item.objects.filter(is_active=True)
    total_items = items.count()

    # Count items with on_hand > 0
    in_stock = 0
    low_stock = 0
    total_value = Decimal('0')

    for item in items.iterator(chunk_size=500):
        qty = item.quantity if isinstance(item.quantity, dict) else {}
        on_hand = qty.get('on_hand', 0) or 0
        if on_hand > 0:
            in_stock += 1
            cost_d = item.cost if isinstance(item.cost, dict) else {}
            avg_cost = cost_d.get('avg') or cost_d.get('standard') or 0
            try:
                total_value += Decimal(str(avg_cost)) * Decimal(str(on_hand))
            except Exception:
                pass
        inv_min = qty.get('min', 0) or 0
        if on_hand > 0 and inv_min > 0 and on_hand <= inv_min:
            low_stock += 1

    avg_turns = items.aggregate(avg=Avg('annual_turns'))['avg'] or 0

    return {
        'total_items': total_items,
        'in_stock': in_stock,
        'low_stock_count': low_stock,
        'total_value': float(total_value),
        'avg_turns': float(avg_turns),
    }


def get_velocity_report(params):
    from apps.products.models import Item

    items = Item.objects.filter(is_active=True)
    categories = {'star': 0, 'volume-driver': 0, 'normal': 0, 'dead-capital': 0, '': 0}
    for cat, count in items.values_list('velocity_category').annotate(c=Count('id')):
        categories[cat or ''] = count

    return {
        'star': categories.get('star', 0),
        'volume_driver': categories.get('volume-driver', 0),
        'normal': categories.get('normal', 0),
        'dead_capital': categories.get('dead-capital', 0),
        'uncategorized': categories.get('', 0),
        'total_items': sum(categories.values()),
    }


def get_accounting_dashboard(params):
    from apps.transactions.models import Cash

    period = params.get('period_days', 30)
    cutoff = _cutoff_ms(period)
    now_ms = int(timezone.now().timestamp() * 1000)

    # AR — what customers owe, from the receivable ledger, as the aged receivables report ages it.
    from apps.accounts.services.aged_receivables import aged_receivables_report
    receivables = aged_receivables_report()
    due = receivables['grand_totals']

    day_30 = now_ms - (30 * 86400000)
    day_60 = now_ms - (60 * 86400000)
    day_90 = now_ms - (90 * 86400000)

    # Cash in period (Cash.amount is a real field, not a shadow)
    from apps.transactions.models.cash import signed_sum
    from apps.transactions.services.cash.cash_pending import ADJUSTMENT_METHODS
    cash_entries = Cash.objects.filter(dt_created__gte=cutoff).exclude(method__in=ADJUSTMENT_METHODS).aggregate(
        count=Count('id'), total=signed_sum())       # money only: an adjustment Cash is never money received (plan 102)

    # AP — what we owe, from the payable ledger, as the aged payables report ages it. A purchase order is
    # not owed: the payable arises when its goods are received.
    from apps.accounts.services.aged_payables import aged_payables_report
    payables = aged_payables_report()
    owed = payables['grand_totals']

    return {
        'held_counts': _held_counts(params, 'invoice', 'receipt', 'cash'),
        'ar': {
            'open_count': sum(line['type'] == 'Invoice' for c in receivables['customers'] for line in c['lines']),
            'open_total': due['balance_due'],
            **{part: due[part] for part in ('future', 'current', 'period_1', 'period_2', 'period_3', 'credits')},
        },
        'ap': {
            'open_count': sum(len(vendor['lines']) for vendor in payables['vendors']),
            'open_total': owed['balance_due'],
            **{group: owed[group] for group in ('future', 'current', 'period_1', 'period_2', 'period_3')},
        },
        'cash_entries': {
            'count': cash_entries['count'] or 0,
            'total': float(cash_entries['total'] or 0),
        },
    }
