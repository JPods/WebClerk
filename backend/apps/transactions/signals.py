"""
Transaction signals — inventory tracking and header-link maintenance.

Signal factory eliminates ~600 lines of copy-pasted code for 5 line types.
Each line model (QuoteLine, OrderLine, InvoiceLine, PurchaseLine,
WorkOrderLine) registers the same pre_save/post_save/post_delete pattern via
``register_line_inventory_signals()`` and ``register_line_header_links()``.

Header-level status-change + notification signals remain explicit because
their logic genuinely differs per model.
"""
from __future__ import annotations
import json
import logging
from decimal import Decimal

logger = logging.getLogger(__name__)
from django.db.models.signals import post_save, pre_save, post_delete, pre_delete
from apps.transactions.services.line_door import post_line_change
from common.allie_capture import allie_capture as _allie
from django.dispatch import receiver
from apps.transactions.models import (
    QuoteLine, OrderLine, InvoiceLine, PurchaseLine, WorkOrderLine,
    Quote, Order, Invoice, Cash, Purchase, WorkOrder, Receipt, ReceiptLine, TimeEntry,
)
from apps.transactions.services.notify_email import TransactionEmailService


# =============================================================================
# HELPERS
# =============================================================================

def _ensure_refs_dict(refs):
    """Ensure refs is a dict, handling JSON string case."""
    if refs is None:
        return {}
    if isinstance(refs, str):
        try:
            return json.loads(refs)
        except (json.JSONDecodeError, TypeError):
            return {}
    return refs


def _resolve_item_id(line) -> int | None:
    """Extract item ID from any line's ``item`` JSONField or item_fk FK."""
    # Try the FK field first (authoritative)
    fk_id = getattr(line, 'item_fk_id', None)
    if fk_id:
        return fk_id
    # Fall back to JSON item dict
    item = getattr(line, 'item', {}) or {}
    return item.get('id_num') or item.get('id') or item.get('item_id')


def _get_quantity(line) -> Decimal:
    """Get the staged quantity from any line type."""
    qty = getattr(line, 'quantity', {}) or {}
    staged = qty.get('active', 0) or 0
    return Decimal(str(staged))


def _num(v):
    return float(v) if v is not None else None


def _log_line_event(event_type: str, line, transaction, quantity_before=None):
    """A line's inventory change, in the one Log (purpose inventory — Bill, 2026-10-28; it was
    InventoryEvent, with an LLM call per event to restate it). The line save stands whatever
    happens here (Log.write_or_queue)."""
    from apps.core.models.log import Log
    from apps.products.models import Item
    item_ref = getattr(line, 'item', {}) or {}
    item_id = item_ref.get('id_num') or item_ref.get('id') or item_ref.get('item_id')
    item = Item.objects.filter(pk=item_id).values('ida', 'quantity').first() if item_id else None
    buckets = (item or {}).get('quantity') or {}
    qty = getattr(line, 'quantity', {}) or {}
    after = qty.get('active', 0) or 0
    delta = (Decimal(str(after)) - Decimal(str(quantity_before))) if quantity_before is not None else None
    doc_ida = getattr(transaction, 'ida', '') if transaction is not None else ''
    item_code = (item or {}).get('ida') or f'item #{item_id}'
    name = ' '.join(p for p in (event_type.replace('_', ' '), item_code,
                                f'({delta:+g})' if delta is not None else '',
                                f'on {doc_ida}' if doc_ida else '') if p)
    Log.write_or_queue(
        'inventory', event_type, model_name='item', record_id=item_id, name=name,
        details={
            'item_code': (item or {}).get('ida', ''),
            'document': {'model': transaction._meta.model_name, 'id': transaction.pk, 'ida': doc_ida}
                        if transaction is not None else {},
            'line_id': line.pk,
            'quantity_before': _num(quantity_before), 'quantity_after': _num(after),
            'quantity_delta': _num(delta),
            'unit_cost': _num((getattr(line, 'cost', {}) or {}).get('unit')),
            'unit_price': _num((getattr(line, 'price', {}) or {}).get('unit')),
            'on_hand': buckets.get('on_hand'), 'on_order': buckets.get('on_so'),
            'on_purchase': buckets.get('on_po'), 'available': buckets.get('available'),
            'reorder_point': buckets.get('reorder_point'),
            'org_id': getattr(transaction, 'customer_id', None) or getattr(transaction, 'vendor_id', None),
        })


# =============================================================================
# GENERIC SIGNAL FACTORIES
# =============================================================================

def register_line_inventory_signals(
    line_model,
    parent_attr: str,
    parent_model_key: str,
    transaction_type: str,
):
    """Register pre_save / post_save / post_delete inventory-tracking signals.

    Parameters
    ----------
    line_model : Model class
        e.g. ``OrderLine``
    parent_attr : str
        Attribute on the line that points to the parent header, e.g. ``"order"``
    parent_model_key : str
        Key passed to ``LineItemService``, e.g. ``"order"``
    transaction_type : str
        Inventory bucket key, e.g. ``"order"``
    """

    @receiver(post_save, sender=line_model, weak=False)
    def line_saved(sender, instance, created, **kwargs):
        post_line_change(instance)
        _log_line_event(f'{transaction_type}_line_{"add" if created else "update"}',
                         instance, getattr(instance, parent_attr, None),
                         (getattr(instance, '_loaded', None) or {}).get('active'))

    @receiver(post_delete, sender=line_model, weak=False)
    def line_deleted(sender, instance, **kwargs):
        post_line_change(instance, deleted=True)
        _log_line_event(f'{transaction_type}_line_delete', instance,
                         getattr(instance, parent_attr, None), _get_quantity(instance))


def register_line_header_links(line_model, parent_attr: str, link_key: str):
    """Register the signals that keep ``refs.links.<link_key>`` on the parent header: its lines, no more."""

    # Elements are {"id": n} (link_entry's shape — a line bucket copies only its id); a bare
    # int left by the old writer is read as its id (Fable #4, normalize_links rewrites them).
    def _ids(lst):
        return [e.get("id") if isinstance(e, dict) else e for e in lst]

    def _link(header, line_id):
        refs = _ensure_refs_dict(header.refs)
        links = refs.setdefault("links", {})
        lst = links.setdefault(link_key, [])
        if line_id in _ids(lst):
            return
        lst.append({"id": line_id})
        header.refs = refs
        header.save(update_fields=["refs", "dt_modified", "version"])

    def _link_all(header):
        """Every line this header has, and none it had, in one save, at the end of the unit."""
        header.refresh_from_db(fields=['refs', 'version'])
        refs = _ensure_refs_dict(header.refs)
        links = refs.setdefault("links", {})
        ids = list(line_model.objects.filter(**{parent_attr: header})
                   .order_by('id').values_list('id', flat=True))
        current = links.get(link_key) or []
        have = _ids(current)
        merged = [e for e, i in zip(current, have) if i in ids] + [{"id": i} for i in ids if i not in have]
        if merged == current:
            return
        links[link_key] = merged
        header.refs = refs
        header.save(update_fields=["refs", "dt_modified", "version"])

    @receiver(post_save, sender=line_model, weak=False)
    def maintain_header_links(sender, instance, created, **kwargs):
        if not created:
            return
        header = getattr(instance, parent_attr, None)
        if not header:
            return
        # A header's link list is the header's, not each line's: inside a unit of work
        # the whole list is written once, on the way out (save-path review, 2026-09-22).
        from apps.core.services import unit_of_work as uow

        key = ('links', header._meta.model_name, header.pk, link_key)
        if uow.defer(key, lambda: _link_all(header)):
            return
        _link(header, instance.id)

    @receiver(post_delete, sender=line_model, weak=False)
    def drop_header_link(sender, instance, origin=None, **kwargs):
        # A removed line left on the list came back on the form as a blank one (2026-12-19).
        header = getattr(instance, parent_attr, None)
        # the document itself is being deleted with its lines: there is no list left to keep
        if not header or origin == header or getattr(origin, 'model', None) is type(header):
            return
        from apps.core.services import unit_of_work as uow

        key = ('links', header._meta.model_name, header.pk, link_key)
        if not uow.defer(key, lambda: _link_all(header)):
            _link_all(header)


def register_line_totals_signals(line_model, parent_attr: str):
    """Register post_save/post_delete signals that auto-recalculate parent totals.

    When a line is saved or deleted, calls parent.update_sell_cost_totals(persist=True)
    which triggers the matching compute_*_sell_cost_totals() aggregation.

    Wired for all 5 line types: QuoteLine, OrderLine, InvoiceLine,
    PurchaseLine, and WorkOrderLine (see bottom of this file).

    See: readmes/topics/transactions/transactions-totals.md §3 (signal table)
    """

    def _recalc(parent):
        """The one totals engine.

        Receipt inherits the transaction base as of migration 0032, so it has
        update_sell_cost_totals like every other header and takes the first branch. The
        fallback stays for any parent that does not.
        """
        if hasattr(parent, 'update_sell_cost_totals'):
            parent.update_sell_cost_totals(persist=True)
        else:
            from apps.transactions.services.pricing.totals_compute import recalculate_totals
            recalculate_totals(parent.pk, parent._meta.model_name)
            parent.refresh_from_db(fields=['totals'])

    def _recalc_once(parent, instance=None):
        """A document's totals belong to the document, not to each line of it.

        Inside a unit of work this is marked and done once when the unit closes, so
        saving five lines recomputes the invoice once and bumps its version once instead
        of five times (save-path review, 2026-09-22). Outside one — a bare line.save()
        anywhere in the codebase — it happens immediately, exactly as before.
        """
        from apps.core.services import unit_of_work as uow

        key = (parent._meta.model_name, parent.pk)
        if uow.defer(key, lambda: _recalc(parent)):
            return
        _recalc(parent)
        if instance is not None:
            # The engine wrote this line's totals; the caller holds this instance.
            instance.refresh_from_db(fields=['totals'])

    @receiver(post_save, sender=line_model, weak=False)
    def update_totals_on_save(sender, instance, **kwargs):
        parent = getattr(instance, parent_attr, None)
        if parent:
            _recalc_once(parent, instance)

    @receiver(post_delete, sender=line_model, weak=False)
    def update_totals_on_delete(sender, instance, origin=None, **kwargs):
        parent = getattr(instance, parent_attr, None)
        # the document itself is being deleted with its lines: there is nothing left to total
        if parent and origin != parent and getattr(origin, 'model', None) is not type(parent):
            _recalc_once(parent)


# =============================================================================
# REGISTER ALL 6 LINE TYPES
#
# All 6 line types get inventory tracking, header-link maintenance,
# AND totals auto-recalc signals.
# See: readmes/topics/transactions/transactions-totals.md §3 (signal table)
#
# ReceiptLine joined 2026-09-21 (D10). Receiving used to hand-write its own Pending on
# create only, so a receipt-line edit or delete moved the money and not the stock.
# Bill: "every change in inventory and cash should generate a pending record."
# =============================================================================

_LINE_CONFIG = [
    # (model,         parent_attr,  model_key,    txn_type,         link_key)
    (QuoteLine,      'quote',      'quote',      'quote',          'quote_line'),
    (OrderLine,      'order',      'order',      'order',          'order_line'),
    (InvoiceLine,    'invoice',    'invoice',    'invoice',        'invoice_line'),
    (PurchaseLine,   'purchase',   'purchase',   'purchase',       'purchase_line'),
    (WorkOrderLine,  'workorder',  'workorder',  'workorder',      'workorder_line'),
    (ReceiptLine,    'receipt',    'receipt',    'receipt',        'receipt_line'),
]

for _model, _parent, _key, _txn, _link in _LINE_CONFIG:
    register_line_inventory_signals(_model, _parent, _key, _txn)
    register_line_header_links(_model, _parent, _link)

# Line types that auto-recalculate parent header totals on save/delete.
# (Previously only QuoteLine was wired; all types added Feb 2026.)
register_line_totals_signals(QuoteLine, 'quote')
register_line_totals_signals(OrderLine, 'order')
register_line_totals_signals(InvoiceLine, 'invoice')
register_line_totals_signals(PurchaseLine, 'purchase')
register_line_totals_signals(WorkOrderLine, 'workorder')
# A payable's money comes from its own lines (Bill, 2026-09-19), so a receipt line
# recalculates its receipt.
register_line_totals_signals(ReceiptLine, 'receipt')


# =============================================================================
# PARENT LINE — a child's active drives its parent line's remaining
# =============================================================================
# readmes/transactions/line-quantity.md. Registered on the model, not in each
# save path, so /save, /wcapi, convert, line_manage and fulfillment all reach the
# parent the same way. Not suppressed by _pending_created: that flag is about
# inventory pending, not about the parent's backlog.

def register_line_parent_signals(line_model):
    from apps.transactions.services.line_parent import parent_spec, refresh_parent_line

    model_name = line_model._meta.model_name

    def parent_name(instance):
        # Which parent table this child consumes (an invoice line: order or quote), from its refs.
        spec = parent_spec(instance)
        return spec[0] if spec else None

    @receiver(post_save, sender=line_model, weak=False)
    def refresh_parent_on_save(sender, instance, created, **kwargs):
        current_pid = instance.parent_line_id
        current_active = float((instance.quantity or {}).get('active', 0) or 0)
        loaded = getattr(instance, '_loaded', None)   # re-taken by save() after this runs

        if created or loaded is None:
            refresh_parent_line(model_name, current_pid, parent_name(instance))
        elif loaded['parent_line_id'] != current_pid:
            refresh_parent_line(model_name, loaded['parent_line_id'], parent_name(instance))
            refresh_parent_line(model_name, current_pid, parent_name(instance))
        elif loaded['active'] != current_active:
            refresh_parent_line(model_name, current_pid, parent_name(instance))

    @receiver(post_delete, sender=line_model, weak=False)
    def refresh_parent_on_delete(sender, instance, **kwargs):
        refresh_parent_line(model_name, instance.parent_line_id, parent_name(instance))


register_line_parent_signals(OrderLine)
register_line_parent_signals(InvoiceLine)
# The buy chain works the same way: a receipt line reduces the purchase line it received
# against (Bill, 2026-09-19 — one receiving path).
register_line_parent_signals(ReceiptLine)
# A workorder line has no child lines: what happens to it is recorded in its own
# events[], appended by the pending applier (Bill, 2026-09-20).


# =============================================================================
# DOCUMENT DISCOUNT → LINE DISCOUNTS (Bill, 2026-09-19)
# A discount line saved on a quote, order or invoice is spread into the
# product lines' own discounts, then kept at zero as the record of what was
# applied. Every discount and every tax is then a line's.
# =============================================================================

def register_discount_line_spread(line_model):
    @receiver(post_save, sender=line_model, weak=False)
    def spread_on_save(sender, instance, created, **kwargs):
        if (instance.line_type or '') != 'discount':
            return
        from apps.transactions.services.pricing.document_discount import on_discount_line_saved
        on_discount_line_saved(instance, created)

    @receiver(post_delete, sender=line_model, weak=False)
    def remove_on_delete(sender, instance, **kwargs):
        if (instance.line_type or '') != 'discount':
            return
        from apps.transactions.services.pricing.document_discount import remove_discount_line
        remove_discount_line(instance)


for _sell_line_model in (QuoteLine, OrderLine, InvoiceLine):
    register_discount_line_spread(_sell_line_model)


# =============================================================================
# LINE CONTACTS (readme 109 P6; Bill, 2026-11-12)
# A deleted line's contacts no longer list it. The save side is the line's own
# save (base_line_model.py), which has the "before" this needs.
# =============================================================================

def register_line_contacts(line_model):
    @receiver(post_delete, sender=line_model, weak=False)
    def unlink_contacts_on_delete(sender, instance, **kwargs):
        from apps.transactions.services import line_contacts
        line_contacts.unlink(instance)


for _sell_line_model in (QuoteLine, OrderLine, InvoiceLine):
    register_line_contacts(_sell_line_model)


# =============================================================================
# HEADER TAX CHANGE → RECOMPUTE
#
# Totals were recomputed only when a line was saved, so a tax rate set or
# changed on the header had no effect until some line was saved again.
# A change to finance (jurisdiction, rate) now recomputes the totals itself.
# recalculate_totals saves with update_fields=['totals', …], which never
# includes finance, so this cannot loop.
# =============================================================================

_RECOMPUTE_FIELDS = ('finance', 'allocations')


def register_header_finance_recompute(header_model):
    """A change to the header's tax settings (finance) or its document-level
    inputs (allocations: discount, shipping, other) recomputes the totals."""
    @receiver(pre_save, sender=header_model, weak=False)
    def remember_inputs(sender, instance, **kwargs):
        update_fields = kwargs.get('update_fields')
        watched = [f for f in _RECOMPUTE_FIELDS
                   if update_fields is None or f in update_fields]
        if not instance.pk or not watched:
            instance._inputs_before = None
            return
        row = sender.objects.filter(pk=instance.pk).values(*watched).first()
        instance._inputs_before = {f: (row or {}).get(f) or {} for f in watched}

    @receiver(post_save, sender=header_model, weak=False)
    def recompute_on_input_change(sender, instance, created, **kwargs):
        before = getattr(instance, '_inputs_before', None)
        instance._inputs_before = None
        if created or before is None:
            return
        if any((getattr(instance, f, None) or {}) != old for f, old in before.items()):
            instance.update_sell_cost_totals(persist=True)


# Receipt included since 2026-09-20: its landed cost (allocations.freight / duty /
# handling / vat) is a header input, and without this signal entering it changed nothing.
# The line signal below was already wired, so touching any line corrected the total — which
# is how the defect hid: the money was right whenever anything else happened to be saved.
for _header_model in (Quote, Order, Invoice, Purchase, WorkOrder, Receipt):
    register_header_finance_recompute(_header_model)


# An invoice's ledger reads its total, terms and customer. The total's change reaches it
# through the recompute; a change of terms or customer with the same total rebuilt nothing
# once /wcapi/transaction/save/ (which rebuilt on every save) was deleted. Bill, 2026-09-24:
# rebuild when any of them changes. The rebuild is marked, so it happens once per save.
_LEDGER_INPUTS = ('terms', 'customer_id')


@receiver(pre_save, sender=Invoice)
def remember_ledger_inputs(sender, instance, **kwargs):
    update_fields = kwargs.get('update_fields')
    if not instance.pk or (update_fields is not None and not
                           {'terms', 'customer', 'customer_id'}
                           & set(update_fields)):
        instance._ledger_inputs_before = None
        return
    instance._ledger_inputs_before = sender.objects.filter(pk=instance.pk) \
        .values(*_LEDGER_INPUTS).first()


@receiver(post_save, sender=Invoice)
def rebuild_ledger_on_input_change(sender, instance, created, **kwargs):
    before = getattr(instance, '_ledger_inputs_before', None)
    instance._ledger_inputs_before = None
    if created or not before:
        return
    if any(getattr(instance, f, None) != before.get(f) for f in _LEDGER_INPUTS):
        from apps.accounts.services.ledger_balance import rebuild_invoice_ledger
        rebuild_invoice_ledger(instance)


# =============================================================================
# HEADER STATUS-CHANGE + NOTIFICATION SIGNALS
#
# An effect of a status change — an email, an Allie event, an agent-bus note — is keyed
# on the transition, not on "a save happened" (plan §11.6c: shipping saves the invoice
# three times), and runs after the commit, so a save that rolls back tells no one.
# =============================================================================

def _moved_to(instance, kwargs, statuses) -> bool:
    """This save wrote the status, and it moved into one of ``statuses``."""
    update_fields = kwargs.get('update_fields')
    if update_fields is not None and 'status' not in update_fields:
        return False
    status = getattr(instance, 'status', None)
    return status in statuses and getattr(instance, '_original_status', None) != status


def _after_commit(work) -> None:
    from django.db import transaction as db_transaction
    db_transaction.on_commit(work)


@receiver(pre_save, sender=Quote)
def track_quote_status_change(sender, instance: Quote, **kwargs):
    if instance.pk:
        try:
            instance._original_status = Quote.objects.get(pk=instance.pk).status
        except Quote.DoesNotExist:
            instance._original_status = None
    else:
        instance._original_status = None


@receiver(post_save, sender=Quote)
def send_quote_submitted_notification(sender, instance: Quote, created, **kwargs):
    if not created and _moved_to(instance, kwargs, {instance.STATUS_RELEASED}):
        TransactionEmailService.after_commit(instance)


@receiver(post_save, sender=Order)
def send_order_created_notification(sender, instance: Order, created, **kwargs):
    if created:
        TransactionEmailService.after_commit(instance)


@receiver(pre_save, sender=Invoice)
def track_invoice_status_change(sender, instance: Invoice, **kwargs):
    if instance.pk:
        try:
            instance._original_status = Invoice.objects.get(pk=instance.pk).status
        except Invoice.DoesNotExist:
            instance._original_status = None
    else:
        instance._original_status = None


@receiver(post_save, sender=Invoice)
def send_invoice_sent_notification(sender, instance: Invoice, created, **kwargs):
    from apps.transactions.services.status_moves import moved_by_system
    if moved_by_system():        # paid -> released, or a data fix: nobody sent an invoice
        return
    if not created and _moved_to(instance, kwargs, {instance.STATUS_RELEASED}):
        TransactionEmailService.after_commit(instance)


@receiver(pre_save, sender=Cash)
def track_cash_status_change(sender, instance: Cash, **kwargs):
    if instance.pk:
        try:
            instance._original_status = Cash.objects.get(pk=instance.pk).status
        except Cash.DoesNotExist:
            instance._original_status = None
    else:
        instance._original_status = None


@receiver(post_save, sender=Cash)
def send_cash_received_notification(sender, instance: Cash, created, **kwargs):
    if not created and _moved_to(instance, kwargs, {'complete'}):
        TransactionEmailService.after_commit(instance)


@receiver(post_save, sender=Receipt)
def create_receipt_ledger(sender, instance, created, **kwargs):
    """A payable's ledger echoes the payable, as an invoice's does (Bill, 2026-09-19)."""
    try:
        from apps.accounts.services.ledger_balance import on_receipt_save
        on_receipt_save(instance)
    except Exception:
        import logging
        logging.getLogger('transactions.signals').warning(
            "Failed to create ledger for receipt #%s", instance.pk, exc_info=True)


@receiver(post_save, sender=Cash)
def create_cash_ledger(sender, instance: Cash, created, **kwargs):
    """Create/replace negative ledger record and update org aging balances."""
    try:
        from apps.accounts.services.ledger_balance import on_cash_save
        on_cash_save(instance)
    except Exception:
        import logging
        logging.getLogger('transactions.signals').warning(
            "Failed to create ledger for cash #%s", instance.pk, exc_info=True
        )
    # Detect late-payment erosion (carrying cost)
    try:
        from apps.accounts.services.value_erosion import detect_late_payment
        detect_late_payment(instance)
    except Exception:
        import logging
        logging.getLogger('transactions.signals').warning(
            "Failed to detect late-payment erosion for cash #%s", instance.pk, exc_info=True
        )


@receiver(post_save, sender=Cash)
def update_order_received(sender, instance: Cash, created, **kwargs):
    """When a cash entry references an order, update order.totals.received and balance."""
    if not created:
        return
    try:
        refs = instance.refs if isinstance(instance.refs, dict) else {}
        order_ids = refs.get('order_ids', [])
        source = refs.get('source', {})
        if source.get('type') == 'order' and source.get('id'):
            oid = source['id']
            if oid not in order_ids:
                order_ids = list(order_ids) + [oid]
        if not order_ids:
            return

        from apps.transactions.services.cash.cash_pending import _applied
        from apps.transactions.services.pricing.totals_compute import update_received
        for oid in order_ids:
            try:
                order = Order.objects.get(pk=oid)
            except Order.DoesNotExist:
                continue
            # What an order has received is what has been APPLIED to it, not the face
            # value of every cash record that mentions it. This used to sum p.amount, so
            # a payment split across documents counted in full against each of them, and
            # it read refs.order_ids — a denormalized cache, not a source of truth.
            # convert.py already states the rule: "someone applies it, which creates the
            # application record received is computed from" (fixed 2026-09-20).
            update_received(order, _applied(order_id=oid))
    except Exception:
        import logging
        logging.getLogger('transactions.signals').warning(
            "Failed to update order received for cash #%s", instance.pk, exc_info=True
        )


# =============================================================================
# ALLIE CAPTURE — development process + transaction monitoring
# Fire-and-forget. These receivers never block the request cycle.
# =============================================================================

@receiver(post_save, sender=Order)
def allie_order_event(sender, instance: Order, created, **kwargs):
    event = "order_created" if created else "order_updated"
    message, data = (f"Order #{instance.pk}",
                     {"id": instance.pk, "status": getattr(instance, "status", "")})
    _after_commit(lambda: _allie(event, message, data))


@receiver(post_save, sender=Invoice)
def allie_invoice_event(sender, instance: Invoice, created, **kwargs):
    status = getattr(instance, "status", "")
    released = getattr(instance, "STATUS_RELEASED", "released")
    complete  = getattr(instance, "STATUS_COMPLETE", "complete")
    # Distinguish the fulfillment boundary from generic updates.
    # order_fulfilled fires on STATUS_RELEASED (standard) or STATUS_COMPLETE
    # (JPods trip invoices — created directly at complete, no released step).
    fulfillment_statuses = {released, complete}
    from apps.transactions.services.status_moves import moved_by_system
    if moved_by_system():        # the system's own status move is an update, not a fulfillment
        fulfillment_statuses = set()
    if status in fulfillment_statuses and (created or _moved_to(instance, kwargs,
                                                                fulfillment_statuses)):
        event = "order_fulfilled"
    elif created:
        event = "invoice_created"
    else:
        event = "invoice_updated"
    message, data = (f"Invoice #{instance.pk} status={status}",
                     {"id": instance.pk, "status": status,
                      "order": getattr(instance, "order_id", None)})
    _after_commit(lambda: _allie(event, message, data))


@receiver(post_save, sender=Cash)
def allie_cash_event(sender, instance: Cash, created, **kwargs):
    status = getattr(instance, "status", "")
    event = "cash_created" if created else f"cash_{status}"
    message, data = (f"Cash #{instance.pk} status={status}",
                     {"id": instance.pk, "status": status})
    _after_commit(lambda: _allie(event, message, data))


# =============================================================================
# AGENT BUS — notify Alice of transaction events
# Fire-and-forget. Signal failure must never break the save.
# =============================================================================

def _bus_notify(model_name, instance, created):
    """Send transaction event to Alice via the agent message bus — after the commit, with
    the values as saved (the bus writes on its own connection; a rollback cannot undo it)."""
    try:
        from apps.core.services.agent_bus import send_to_bus
        event = 'created' if created else 'updated'
        ida = getattr(instance, 'ida', '') or f'{model_name}({instance.pk})'
        status = getattr(instance, 'status', '')
        total = float(getattr(instance, 'total', 0) or 0)
        balance = float(getattr(instance, 'balance', 0) or 0)
        subject = f'{model_name} {ida} {event}'
        context = {'model': model_name.lower(), 'id': instance.pk, 'ida': ida, 'event': event,
                   'status': status, 'total': total, 'balance': balance}
        _after_commit(lambda: send_to_bus('wc3', 'alice', subject, category='transaction',
                                          context=context))
    except Exception:
        pass


@receiver(post_save, sender=Order)
def bus_order_saved(sender, instance, created, **kwargs):
    _bus_notify('Order', instance, created)


@receiver(post_save, sender=Invoice)
def bus_invoice_saved(sender, instance, created, **kwargs):
    _bus_notify('Invoice', instance, created)


@receiver(post_save, sender=Quote)
def bus_quote_saved(sender, instance, created, **kwargs):
    _bus_notify('Quote', instance, created)


@receiver(post_save, sender=Purchase)
def bus_purchase_saved(sender, instance, created, **kwargs):
    _bus_notify('Purchase', instance, created)


@receiver(post_save, sender=Cash)
def bus_cash_saved(sender, instance, created, **kwargs):
    try:
        from apps.core.services.agent_bus import send_to_bus
        event = 'created' if created else 'updated'
        status = getattr(instance, 'status', '')
        subject = f'Cash #{instance.pk} {event}'
        context = {'model': 'cash', 'id': instance.pk, 'event': event, 'status': status}
        _after_commit(lambda: send_to_bus('wc3', 'alice', subject, category='transaction',
                                          context=context))
    except Exception:
        pass


@receiver(post_save, sender=TimeEntry, weak=False)
def cover_order_line_on_time(sender, instance, **kwargs):
    """Q529: a line added for hours holds them as they are typed or clocked (cover_order_line)."""
    if instance.order_line_id:
        from apps.transactions.services.time_billing import cover_order_line
        cover_order_line(instance.order_line_id)


@receiver(pre_delete, sender=InvoiceLine, weak=False)
def release_billed_time_on_delete(sender, instance, **kwargs):
    """The hours a deleted invoice line billed are ready to bill again."""
    from apps.transactions.services.time_billing import release
    release(instance.pk)


@receiver(post_delete, sender=InvoiceLine, weak=False)
def undo_raise_on_delete(sender, instance, **kwargs):
    """Q515: the order line this deleted line raised drops back by that raise."""
    from apps.transactions.services.time_billing import undo_raise
    undo_raise(instance)


@receiver(post_save, sender=InvoiceLine, weak=False)
def release_billed_time_at_zero(sender, instance, **kwargs):
    """An invoice line set to 0, on an invoice not journalized, bills no hours: they are let go."""
    if float((instance.quantity or {}).get('active') or 0) != 0 or not instance.time_entries.exists():
        return
    if getattr(instance.invoice, 'dt_journaled', 0):
        return
    from apps.transactions.services.time_billing import release, undo_raise
    release(instance.pk)
    undo_raise(instance)
