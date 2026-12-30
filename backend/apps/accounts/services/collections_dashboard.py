"""Collections dashboard data service.

Provides summary data for the collections dashboard widgets:
- Top past-due customers
- Days Sales Outstanding (DSO)
- Cash received this week
- Collection action counts
- Broken promises (overdue collection actions)

And per-customer health data:
- Aging breakdown
- Credit utilization
- Cash velocity and trend
- Health score (green / yellow / red)
"""
import logging
from datetime import timedelta
from decimal import Decimal
from typing import Any, Dict, Optional

from django.apps import apps as dj_apps
from django.db.models import Sum, Count, Q, F, Avg
from datetime import timezone as dt_timezone   # django.utils.timezone.utc was removed in Django 5
from django.utils import timezone

from apps.transactions.services.ended import worth_nothing as _worth_nothing
from apps.transactions.services.validate_status import standing_documents

logger = logging.getLogger(__name__)


def get_collections_dashboard() -> Dict[str, Any]:
    """Return all collections dashboard data in one call."""
    return {
        'top_past_due': _get_top_past_due(),
        'dso_current': _get_dso_current(),
        'cash_this_week': _get_cash_this_week(),
        'collection_actions': _get_collection_actions(),
        'promises_broken': _get_promises_broken(),
        'dt_generated': int(timezone.now().timestamp() * 1000),
    }


def get_customer_health(customer_id: int) -> Dict[str, Any]:
    """Return health data for a single customer."""
    OrgBase = dj_apps.get_model('orgs', 'OrgBase')

    try:
        customer = OrgBase.objects.get(pk=customer_id)
    except OrgBase.DoesNotExist:
        return {'error': f'Customer {customer_id} not found'}

    aging = _extract_aging(customer)
    balance_due = aging['balance_due']
    credit_limit = _figure(customer, 'credit', 'limit')
    available_credit = float(credit_limit - Decimal(str(balance_due)))

    velocity_data = _get_cash_velocity(customer_id)
    last_cash = _get_last_cash(customer_id)
    open_invoices = _get_open_invoices(customer_id)

    # Health score
    health_score = _calculate_health_score(aging, velocity_data['cash_velocity'])

    return {
        'aging': aging,
        'credit_limit': float(credit_limit),
        'available_credit': available_credit,
        'cash_velocity': velocity_data['cash_velocity'],
        'velocity_trend': velocity_data['velocity_trend'],
        'last_cash': last_cash,
        'open_invoices': open_invoices,
        'health_score': health_score,
        'dt_generated': int(timezone.now().timestamp() * 1000),
    }


# ── Private helpers ──────────────────────────────────────────────────


def _get_top_past_due() -> list:
    """Top 10 customers by total past-due amount."""
    OrgBase = dj_apps.get_model('orgs', 'OrgBase')
    Cash = dj_apps.get_model('transactions', 'Cash')

    customers = OrgBase.objects.filter(
        org_type='customer', is_active=True, )

    past_due_list = []
    for cust in customers:
        p1, p2, p3 = (_figure(cust, 'aging', p) for p in ('period_1', 'period_2', 'period_3'))
        past_due_total = p1 + p2 + p3

        if past_due_total <= 0:
            continue

        # Days oldest — estimate from aging buckets
        if p3 > 0:
            days_oldest = 90
        elif p2 > 0:
            days_oldest = 60
        elif p1 > 0:
            days_oldest = 30
        else:
            days_oldest = 0

        # Last cash for this customer
        last_pmt = (
            Cash.objects.filter(
                customer_id=cust.pk, type='cash-in',
                is_active=True,
            ).exclude(_worth_nothing(Cash))
            .order_by('-dt_cash')
            .values('dt_cash', 'amount')
            .first()
        )

        past_due_list.append({
            'company': cust.display_name,
            'ida': cust.ida,
            'balance_due': float(past_due_total),
            'days_oldest': days_oldest,
            'last_cash_date': (
                last_pmt['dt_cash'].isoformat() if last_pmt and last_pmt['dt_cash'] else None
            ),
            'last_cash_amount': float(last_pmt['amount']) if last_pmt else None,
        })

    # Sort by balance_due descending, return top 10
    past_due_list.sort(key=lambda x: x['balance_due'], reverse=True)
    return past_due_list[:10]


def _get_dso_current() -> Dict[str, Any]:
    """Current DSO = (total AR / total credit sales last 90 days) * 90."""
    OrgBase = dj_apps.get_model('orgs', 'OrgBase')
    Invoice = dj_apps.get_model('transactions', 'Invoice')

    # Total AR from aging summary
    customers = OrgBase.objects.filter(
        org_type='customer', is_active=True, )
    total_ar = sum((_figure(cust, 'balances', 'due') for cust in customers), Decimal('0'))

    # Credit sales last 90 days — every invoice that stands, whatever ordinary status it has (Bill, Q831). A document
    # figure, as the receivable over it is: a no-journal invoice is held out of the GL and nothing else (Q823).
    ninety_days_ago = timezone.now() - timedelta(days=90)
    ninety_days_ago_ms = int(ninety_days_ago.timestamp() * 1000)

    from common.json_lookups import totals_total
    credit_sales = Invoice.objects.filter(
        standing_documents(),
        invoice_type='invoice',
        is_active=True,
        dt_created__gte=ninety_days_ago_ms,
    ).annotate(_total=totals_total()).aggregate(total=Sum('_total'))

    total_sales = Decimal(str(credit_sales['total'] or 0))

    if total_sales > 0:
        dso = float((total_ar / total_sales) * 90)
    else:
        dso = 0.0

    return {
        'dso': round(dso, 1),
        'total_ar': float(total_ar),
        'credit_sales_90d': float(total_sales),
    }


def _get_cash_this_week() -> Dict[str, Any]:
    """Total cash received in last 7 days with daily breakdown."""
    Cash = dj_apps.get_model('transactions', 'Cash')

    now = timezone.now()
    week_ago = now - timedelta(days=7)

    received = Cash.objects.filter(
        type='cash-in',
        is_active=True,
        dt_cash__gte=week_ago,
    ).exclude(_worth_nothing(Cash))         # a payment that was canceled, voided or failed is no money received (Q875)

    totals = received.aggregate(
        total=Sum('amount'),
        count=Count('id'),
    )

    # Daily breakdown
    daily = []
    for day_offset in range(7):
        day_start = (now - timedelta(days=6 - day_offset)).replace(
            hour=0, minute=0, second=0, microsecond=0,
        )
        day_end = day_start + timedelta(days=1)
        day_data = received.filter(
            dt_cash__gte=day_start, dt_cash__lt=day_end,
        ).aggregate(total=Sum('amount'), count=Count('id'))

        daily.append({
            'date': day_start.strftime('%Y-%m-%d'),
            'total': float(day_data['total'] or 0),
            'count': day_data['count'],
        })

    return {
        'total': float(totals['total'] or 0),
        'count': totals['count'],
        'daily': daily,
    }


def _get_collection_actions() -> Dict[str, Any]:
    """Count of open collection actions and how many are overdue."""
    Action = dj_apps.get_model('core', 'Action')

    now_ms = int(timezone.now().timestamp() * 1000)

    open_collection = Action.objects.filter(
        project_name='collection',
        is_active=True,
    ).exclude(
        kanban_column='Complete',
    )

    total_open = open_collection.count()
    overdue = open_collection.filter(
        dt_deadline__gt=0,
        dt_deadline__lt=now_ms,
    ).count()

    return {
        'open': total_open,
        'overdue': overdue,
    }


def _get_promises_broken() -> int:
    """Count of collection actions still open past their deadline — broken promises."""
    Action = dj_apps.get_model('core', 'Action')

    now_ms = int(timezone.now().timestamp() * 1000)

    return Action.objects.filter(
        project_name='collection',
        is_active=True,
        dt_deadline__gt=0,
        dt_deadline__lt=now_ms,
    ).exclude(
        kanban_column='Complete',
    ).count()


def _figure(customer, block: str, name: str) -> Decimal:
    """One stored figure, financial.customer.<block>.<name>, where store_aging and update_org_balances
    write it (accounts/services/ledger_balance.py; the shape is common/schemas/org_aspects.py)."""
    figures = ((customer.financial or {}).get('customer') or {}).get(block) or {}
    return Decimal(str(figures.get(name) or 0))


def _extract_aging(customer) -> Dict[str, Any]:
    """What the customer owes: all of it, what is not late yet, and what is late by age."""
    return {
        'current': float(_figure(customer, 'balances', 'current')),       # not late, however far off
        'past_1_30': float(_figure(customer, 'aging', 'period_1')),
        'past_31_60': float(_figure(customer, 'aging', 'period_2')),
        'past_61': float(_figure(customer, 'aging', 'period_3')),
        'balance_due': float(_figure(customer, 'balances', 'due')),
    }


def _get_cash_velocity(customer_id: int) -> Dict[str, Any]:
    """Average days between invoice date and cash date for last 10 cash_entries.

    Also compares last 5 vs prior 5 for trend.
    """
    Cash = dj_apps.get_model('transactions', 'Cash')

    # Get last 10 received cash that have an invoice
    cash_entries = (
        Cash.objects.filter(
            customer_id=customer_id,
            type='cash-in',
            is_active=True,
            invoice__isnull=False,
        ).exclude(_worth_nothing(Cash))
        .select_related('invoice')
        .order_by('-dt_cash')[:10]
    )

    velocities = []
    for pmt in cash_entries:
        if pmt.dt_cash and pmt.invoice and pmt.invoice.dt_created:
            # invoice.dt_created is epoch ms, dt_cash is DateTimeField
            invoice_dt = timezone.datetime.fromtimestamp(
                pmt.invoice.dt_created / 1000, tz=dt_timezone.utc,
            )
            delta = (pmt.dt_cash - invoice_dt).days
            if delta >= 0:
                velocities.append(delta)

    if not velocities:
        return {'cash_velocity': None, 'velocity_trend': 'unknown'}

    avg_velocity = sum(velocities) / len(velocities)

    # Trend: compare last 5 vs prior 5
    # velocities[0] is most recent
    if len(velocities) >= 6:
        recent_5 = sum(velocities[:5]) / 5
        prior_5 = sum(velocities[5:]) / len(velocities[5:])
        if recent_5 < prior_5 - 3:
            trend = 'improving'
        elif recent_5 > prior_5 + 3:
            trend = 'deteriorating'
        else:
            trend = 'stable'
    else:
        trend = 'insufficient_data'

    return {
        'cash_velocity': round(avg_velocity, 1),
        'velocity_trend': trend,
    }


def _get_last_cash(customer_id: int) -> Optional[Dict[str, Any]]:
    """Most recent cash for a customer."""
    Cash = dj_apps.get_model('transactions', 'Cash')

    pmt = (
        Cash.objects.filter(
            customer_id=customer_id,
            type='cash-in',
            is_active=True,
        ).exclude(_worth_nothing(Cash))
        .order_by('-dt_cash')
        .values('dt_cash', 'amount')
        .first()
    )
    if not pmt:
        return None
    return {
        'date': pmt['dt_cash'].isoformat() if pmt['dt_cash'] else None,
        'amount': float(pmt['amount']),
    }


def _get_open_invoices(customer_id: int) -> Dict[str, Any]:
    """Count and total of invoices with balance > 0 for a customer."""
    Invoice = dj_apps.get_model('transactions', 'Invoice')

    from common.json_lookups import totals_balance
    open_inv = Invoice.objects.filter(
        customer_id=customer_id,
        invoice_type='invoice',
        is_active=True,
    ).annotate(_bal=totals_balance()).filter(_bal__gt=0).aggregate(
        count=Count('id'),
        total=Sum('_bal'),
    )

    return {
        'count': open_inv['count'],
        'total': float(open_inv['total'] or 0),
    }


def _calculate_health_score(aging: Dict[str, Any], velocity: Optional[float]) -> str:
    """Simple health score: green, yellow, red.

    Red:    past_61 > 0 OR velocity > 45 days
    Yellow: past_1_30 + past_31_60 > 0 OR velocity > 30 days
    Green:  current only, velocity <= 30 days
    """
    if aging['past_61'] > 0:
        return 'red'
    if velocity is not None and velocity > 45:
        return 'red'
    if aging['past_31_60'] > 0:
        return 'yellow'
    if aging['past_1_30'] > 0:
        return 'yellow'
    if velocity is not None and velocity > 30:
        return 'yellow'
    return 'green'
