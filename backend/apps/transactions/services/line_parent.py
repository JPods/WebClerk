"""Parent-child line quantities — the one place a child reaches its parent line.

Definitions: readmes/transactions/line-quantity.md

Parent-child exists for the pairs whose child consumes the parent's quantity:
    quote_line    -> order_line
    quote_line    -> invoice_line   (over the counter; the lead, 2026-11-08: the quote's
                                      remaining misstated the books while this was missing)
    order_line    -> invoice_line
    purchase_line -> receipt_line

The child stores parent_line_id; which parent table it names is read from the key its
refs.source carries (an invoice line's ``order_line_id`` or ``quote_line_id``). A child with
one possible parent needs no key (a receipt line).
The parent's remaining is always recomputed from its children, never decremented:

    parent.remaining = parent.active − Σ child.active

Every other conversion (order -> purchase, clone, cross-type, split) is history in
refs.source only and never touches a source line's quantity or status.
"""
from __future__ import annotations

import logging
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Dict, Optional, Tuple

from django.apps import apps
from django.db import transaction
from django.db.models import Count, DecimalField, Sum
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Cast

logger = logging.getLogger(__name__)

#: child line model -> the parents it may consume, each (parent line model, refs.source key
#: naming the parent line), in the order the key is looked for.
PARENT_OF: Dict[str, Tuple[Tuple[str, str], ...]] = {
    'orderline': (('QuoteLine', 'quote_line_id'),),
    'invoiceline': (('OrderLine', 'order_line_id'), ('QuoteLine', 'quote_line_id')),
    # The buy chain works like the sell chain (Bill, 2026-09-19): receiving a purchase
    # line reduces its remaining through the one writer, never through a 'received' hint.
    'receiptline': (('PurchaseLine', 'purchase_line_id'),),
}

#: parent line model -> the children that consume it, each (child line model, refs.source key).
CHILD_OF: Dict[str, Tuple[Tuple[str, str], ...]] = {
    'quoteline': (('OrderLine', 'quote_line_id'), ('InvoiceLine', 'quote_line_id')),
    'orderline': (('InvoiceLine', 'order_line_id'),),
    'purchaseline': (('ReceiptLine', 'purchase_line_id'),),
}


def parent_spec(line: Any) -> Optional[Tuple[str, str]]:
    """(parent line model, refs.source key) for this child — the one its refs name, else the
    only one it may have; None for a line that consumes nothing."""
    specs = PARENT_OF.get(line._meta.model_name)
    if not specs:
        return None
    refs = line.refs if isinstance(getattr(line, 'refs', None), dict) else {}
    source = refs.get('source') if isinstance(refs.get('source'), dict) else {}
    for spec in specs:
        if source.get(spec[1]) not in (None, '', 0, '0'):
            return spec
    return specs[0] if len(specs) == 1 else None

TRANSFERRED = 'transferred'


def _model(name: str):
    return apps.get_model('transactions', name)


def parent_line_id_from_refs(line: Any) -> Optional[int]:
    """The parent line id named in refs.source for this child model, or None."""
    spec = parent_spec(line)
    if spec is None:
        return None
    source = (line.refs or {}).get('source') if isinstance(line.refs, dict) else None
    raw = (source or {}).get(spec[1]) if isinstance(source, dict) else None
    try:
        return int(raw) if raw not in (None, '', 0, '0') else None
    except (TypeError, ValueError):
        return None


def _children_of(parent, parent_model_name: str):
    """The saved child lines consuming ``parent``, from every child model that may, each filtered
    on its refs key when it could name either of two parents."""
    for child_name, key in CHILD_OF[parent_model_name]:
        qs = _model(child_name).objects.filter(parent_line_id=parent.pk)
        if len(PARENT_OF.get(child_name.lower(), ())) > 1:
            qs = qs.filter(**{f'refs__source__{key}': parent.pk})
        yield from qs.only('price', 'quantity', 'refs') if hasattr(_model(child_name), 'price') else qs.only('quantity', 'refs')


def _aggregate_children(parent_model_name: str, parent_pk: int) -> Tuple[float, int]:
    # A deleted child consumes nothing: deleting an invoice or receipt line gives the
    # parent line its remaining back (found 2026-09-19, latent — no such rows in wc_demo yet).
    total, count = 0.0, 0
    for child_name, key in CHILD_OF[parent_model_name]:
        Child = _model(child_name)
        qs = Child.objects.filter(parent_line_id=parent_pk)
        if len(PARENT_OF.get(child_name.lower(), ())) > 1:
            # A child that may consume either of two parents says which in refs.source; the
            # bare id could name a line of the other table.
            qs = qs.filter(**{f'refs__source__{key}': parent_pk})
        agg = qs.aggregate(
            total=Sum(Cast(KeyTextTransform('active', 'quantity'),
                           DecimalField(max_digits=20, decimal_places=6))),
            count=Count('pk'),
        )
        total += float(agg['total'] or 0)
        count += int(agg['count'] or 0)
    return total, count


def children_active_sum(line: Any) -> Optional[float]:
    """How much of this line has been consumed downstream; None when nothing can.

    One rule — active minus what has been done — with two sources. A document line is
    consumed by child document lines (a quote line by order lines, a purchase line by
    receipt lines). A workorder line is consumed by its own change events, which live in
    its ``events[]`` because nobody sends them anywhere (Bill, 2026-09-20).

    Also records line._child_count for apply_transferred_status().
    """
    name = line._meta.model_name
    if name == 'workorderline':
        events = [e for e in (getattr(line, 'events', None) or []) if isinstance(e, dict)]
        line._child_count = len(events)
        if getattr(line, 'line_type', None) in ('count', 'adjust', 'restate'):
            # A correction is done once recorded: its remaining is 0, not active − Σ event qty
            # (an event's qty is the stock it moved, not work done — §16c.2).
            quantity = line.quantity if isinstance(line.quantity, dict) else {}
            return float(quantity.get('active') or 0) if events else 0.0
        return round(sum(float(e.get('qty') or 0) for e in events), 6)
    if name not in CHILD_OF:
        return None
    if line.pk is None:
        line._child_count = 0
        return 0.0
    total, count = _aggregate_children(name, line.pk)
    line._child_count = count
    return total


def _transferred_status(line: Any) -> Optional[str]:
    """The status this parent line should carry, or None to leave it alone.

    transferred  — it has children and active − Σ children.active == 0
    reopened ('') — it was transferred but its children no longer consume it all
    Lines without children keep their status unless a child was just removed.
    """
    if line._meta.model_name not in CHILD_OF:
        return None
    q = line.quantity if isinstance(line.quantity, dict) else {}
    precision = int(q.get('precision', 2) or 2)
    active = float(q.get('active', 0) or 0)
    unconsumed = round(active - float(getattr(line, '_children_sum', 0) or 0), precision)
    has_children = getattr(line, '_child_count', 0) > 0

    if has_children and unconsumed == 0:
        return TRANSFERRED
    if line.status == TRANSFERRED and (has_children or getattr(line, '_children_changed', False)):
        return ''
    return None


def apply_transferred_status(line: Any) -> bool:
    """Set status from the computed quantities. Returns True when status changed."""
    target = _transferred_status(line)
    if target is None or (line.status or '') == target:
        return False
    line.status = target
    return True


def refresh_parent_line(child_model_name: str, parent_line_id: Optional[int],
                        parent_model_name: Optional[str] = None) -> bool:
    """Recompute one parent line from its children. Saves only when something changed.

    ``parent_model_name`` says which parent table when the child may consume either
    (an invoice line: OrderLine or QuoteLine); a child with one parent needs none.
    Obtains the parent line under lock — a child is never edited against a parent
    it has not obtained. Returns True when the parent was saved.
    """
    specs = PARENT_OF.get(child_model_name)
    if not specs or not parent_line_id:
        return False
    parent_name = parent_model_name or (specs[0][0] if len(specs) == 1 else None)
    if parent_name is None:
        logger.warning("[line_parent] %s child #%s: which parent? none named", child_model_name, parent_line_id)
        return False

    from apps.transactions.models.base_line_model import normalize_quantity_map

    Parent = _model(parent_name)
    with transaction.atomic():
        parent = Parent.objects.select_for_update().filter(pk=parent_line_id).first()
        if parent is None:
            logger.warning("[line_parent] %s #%s not found for %s child",
                           parent_name, parent_line_id, child_model_name)
            return False

        stored = parent.quantity if isinstance(parent.quantity, dict) else {}
        total, count = _aggregate_children(parent._meta.model_name, parent.pk)
        parent._children_sum = total
        parent._child_count = count
        parent._children_changed = True

        recomputed = normalize_quantity_map(
            stored, transaction_type=parent._meta.model_name, children_sum=total,
        )
        status_target = _transferred_status(
            _with_quantity(parent, recomputed)
        )
        # A completed parent is cut to what its children hold, so a child that shrinks or leaves
        # moves the parent's active and cancel as well as its remaining.
        remaining_changed = any(stored.get(k) != recomputed.get(k) for k in ('remaining', 'active', 'cancel'))
        if remaining_changed:
            parent.quantity = recomputed
        status_changed = status_target is not None and (parent.status or '') != status_target
        if not (remaining_changed or status_changed):
            return False

        # The parent's remaining changed, so its own door writes the commitment move.
        parent.save(update_fields=['quantity', 'status', 'dt_modified', 'version'])
        return True


def _with_quantity(line: Any, quantity: Dict[str, Any]) -> Any:
    line.quantity = quantity
    return line


def parent_quantities(child: Any) -> Optional[Dict[str, float]]:
    """parent_active / parent_remaining for a child line being edited (edit-open only).

    Never stored on the child. None for a line with no parent line.
    """
    spec = parent_spec(child)
    if spec is None or not child.parent_line_id:
        return None
    parent = _model(spec[0]).objects.filter(pk=child.parent_line_id).only('quantity').first()
    if parent is None:
        return None
    q = parent.quantity if isinstance(parent.quantity, dict) else {}
    return {
        'parent_active': float(q.get('active', 0) or 0),
        'parent_remaining': float(q.get('remaining', 0) or 0),
    }


def prorate_flat_discount(child: Any) -> None:
    """A new child line takes its share of the parent line's flat discount, on the price and on the
    cost alike (a purchase line's flat discount on cost is shared by its receipt lines).

    A flat discount (discount_amount) belongs to the parent line's whole quantity,
    whether or not the line also carries a percent (the larger of the two applies). Conversion copies the envelope as is,
    so a partial child would carry the full amount, and every split would
    carry it again. Here, at creation only, the child gets:

        share = flat × child.active / parent.active      (rounded)
        the last child (it takes all that remains) gets flat − Σ earlier shares

    so the children's discounts always add up to the parent's. A child whose
    discount no longer equals the parent's (the user typed one) is left alone.
    """
    spec = parent_spec(child)
    if spec is None or not child.parent_line_id:
        return
    if not any((getattr(child, envelope, None) or {}).get('discount_amount') for envelope in ('price', 'cost')
               if isinstance(getattr(child, envelope, None), dict)):
        return
    parent = _model(spec[0]).objects.filter(pk=child.parent_line_id).first()
    if parent is None:
        return
    for envelope in ('price', 'cost'):
        _prorate_flat(child, parent, spec[0].lower(), envelope)


def _prorate_flat(child: Any, parent: Any, parent_kind: str, envelope: str) -> None:
    held, given = getattr(child, envelope, None), getattr(parent, envelope, None)
    if not isinstance(held, dict) or not isinstance(given, dict):
        return
    step = Decimal(1).scaleb(-int(given.get('precision', 2) or 2))
    flat = Decimal(str(given.get('discount_amount') or 0)).quantize(step)
    if flat <= 0 or Decimal(str(held.get('discount_amount') or 0)).quantize(step) != flat:
        return
    parent_active = Decimal(str((parent.quantity or {}).get('active') or 0))
    child_active = Decimal(str((child.quantity or {}).get('active') or 0))
    if parent_active <= 0 or child_active >= parent_active:
        return

    carried = Decimal(0)
    converted = Decimal(0)
    # Every sibling already carrying a share, across all the child models that consume this
    # parent (a quote line's order lines and over-the-counter invoice lines alike).
    for sibling in _children_of(parent, parent_kind):
        carried += Decimal(str((getattr(sibling, envelope, None) or {}).get('discount_amount') or 0))
        converted += Decimal(str((sibling.quantity or {}).get('active') or 0))
    left = max(flat - carried, Decimal(0))

    if child_active >= parent_active - converted:
        share = left
    else:
        share = (flat * child_active / parent_active).quantize(step, rounding=ROUND_HALF_UP)
    setattr(child, envelope, {**held, 'discount_amount': float(min(share, left))})
