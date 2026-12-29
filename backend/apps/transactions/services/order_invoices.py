"""Which invoices an order has: the one rule, for the refusal to cancel or delete an order with an invoice that still
counts (reversal.live_invoices, which leaves out the void ones; Q735) and the end of a rep's edits once an order is invoiced
(Q743, core/services/role_filter.py)."""
from __future__ import annotations

from django.db.models import OuterRef, Q


def invoices_of(order_pk):
    """The invoices of an order, of any status: those whose parent it is, those with a line made from one of its
    lines, and those a package of it shipped on, so one whose parent was lost is found too. ``order_pk`` is an
    id, or an ``OuterRef`` when the rows asked about are orders."""
    from apps.transactions.models import Invoice, InvoiceLine, OrderLine, Package

    def inside(ref):
        """The same order, named from one query further in."""
        return OuterRef(ref) if isinstance(ref, OuterRef) else ref
    lines = OrderLine.objects.filter(order_id=inside(inside(order_pk))).values('pk')
    by_line = InvoiceLine.objects.filter(parent_line_id__in=lines, refs__source__has_key='order_line_id').values('invoice_id')
    by_package = Package.objects.filter(order_id=inside(order_pk), invoice_id__gt=0).values('invoice_id')
    return Invoice.objects.filter(Q(parent_model='order', parent_id=order_pk) | Q(pk__in=by_line) | Q(pk__in=by_package))
