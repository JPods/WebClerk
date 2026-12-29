"""What a customer's open orders still expose the company to: the part of each not invoiced yet.

What was invoiced is owed on the invoice (balances.due), so counting the whole order beside it counted it twice: an
order of 100, fully invoiced and still open, read 200. The part left is worked out here, for the customer's own figures
(ledger_balance), the credit check (validate_credit) and the aged receivables alike.

    left of an order = its total - the sum over its lines of (the line's total x its quantity invoiced / its quantity)

A line's total carries its share of tax, shipping and discount (totals_compute: header total = the sum of its lines'
totals), and its quantity left is quantity.remaining, which line_parent works out from its invoice lines. So an order
fully invoiced has nothing left, whatever the invoice charged for it, and one with no lines is its own total.
"""
from __future__ import annotations

from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal
from typing import Dict, Iterable, Optional


def _d(value) -> Decimal:
    return Decimal(str(value or 0))


def _invoiced(quantity, totals) -> Decimal:
    """The part of a line's total that its invoiced quantity is."""
    quantity = quantity or {}
    active = _d(quantity.get('active'))
    if not active or quantity.get('remaining') is None:
        return Decimal(0)
    left = _d(quantity['remaining']) / active
    return _d((totals or {}).get('total')) * (1 - max(left, Decimal(0)))        # over-shipped: nothing left, not less


def open_orders_left(customer_ids: Iterable[int], exclude_order_id: Optional[int] = None) -> Dict[int, Decimal]:
    """{customer: what is left to invoice on their open orders}, a customer with none left out."""
    from apps.transactions.models import Order, OrderLine
    from apps.transactions.services.validate_status import open_documents
    orders = Order.objects.filter(open_documents('order'), customer_id__in=list(customer_ids)).exclude(pk=exclude_order_id or 0)
    invoiced: Dict[int, Decimal] = defaultdict(Decimal)
    for order_id, quantity, totals in OrderLine.objects.filter(
            order_id__in=orders.values('pk'), is_active=True).values_list('order_id', 'quantity', 'totals'):
        invoiced[order_id] += _invoiced(quantity, totals)
    left: Dict[int, Decimal] = defaultdict(Decimal)
    for pk, customer_id, totals in orders.values_list('pk', 'customer_id', 'totals'):
        left[customer_id] += (_d((totals or {}).get('total')) - invoiced[pk]).quantize(Decimal('0.01'), ROUND_HALF_UP)
    return dict(left)
