import logging

from django.db import OperationalError, models, transaction
from django.db.models.fields.json import KT
from django.utils import timezone
from common.models import CoreModel

logger = logging.getLogger(__name__)

# ── Purposes — the one list (Bill, 2026-10-29) ───────────────────────
# A Pending's purpose names the work it waits to do; model_name names what it is done to, and
# whether it waited on a lock is dt_processed/attempts, never the purpose. The family leads the
# name. Every module takes its purpose from here, and the pending definition's list
# (config.selectlists.purpose) is written from PURPOSES (core 0041).

LINE_ADD = 'inventory-line-add'
QTY_CHANGE = 'inventory-qty-change'
LINE_DELETE = 'inventory-line-delete'
OPENING_PURPOSE = 'inventory-opening'
ALLOCATION_PURPOSE = 'inventory-allocation'
# A shortage recorded when an issue took on_hand below 0 (Bill, 2026-09-21). NOT applied as
# inventory: it stays open (dt_processed=0) as the note of the defect until receipts fill it —
# partly, in metadata.incremental_apply — and never drains to celery.
DEFICIT_PURPOSE = 'inventory-deficit'
CASH_PURPOSE = 'cash-application'
RECEIPT_CASH_PURPOSE = 'cash-application-receipt'
# A payment recorded, corrected or deleted (Bill, Q557). Written processed, with the cash itself
# (cash_door): it moves nothing, so it is no application and is not one of CASH_PURPOSES.
CASH_CHANGE_PURPOSE = 'cash-change'
LEDGER_SYNC_PURPOSE = 'ledger-sync'
BUNDLE_OUT_PURPOSE = 'sync-bundle-out'
# A Log entry whose write failed inside a business save (audit_signals): applied to the log later.
LOG_WRITE_PURPOSE = 'log-write'
# A record whose fields other records copy into refs.links changed: Alice's sweep rewrites the
# copies when load is low (apps/core/services/links_sync.py). One open entry per record.
LINKS_REFRESH_PURPOSE = 'links-refresh'

PURPOSES = {
    LINE_ADD: 'Inventory — a line added moves its item',
    QTY_CHANGE: "Inventory — a line's quantity changed",
    LINE_DELETE: 'Inventory — a line deleted gives its quantity back',
    OPENING_PURPOSE: 'Inventory — stock a rebalance puts on the shelf, in a new layer',
    ALLOCATION_PURPOSE: 'Inventory — goods set aside for an order, or given back',
    DEFICIT_PURPOSE: 'Inventory — a shortage open until receipts fill it',
    CASH_PURPOSE: 'Cash — applied to an invoice (AR)',
    RECEIPT_CASH_PURPOSE: 'Cash — applied to a receipt (AP)',
    CASH_CHANGE_PURPOSE: 'Cash — a payment recorded, corrected or deleted',
    LEDGER_SYNC_PURPOSE: "Ledger — an invoice's ledger rebuilt, with its customer's balance",
    BUNDLE_OUT_PURPOSE: 'Sync — a bundle to send over a connection',
    LOG_WRITE_PURPOSE: 'Log — an entry whose first write failed',
    LINKS_REFRESH_PURPOSE: "Links — a record changed that other records copy; Alice's sweep rewrites the copies",
}

# Applied to the item by _apply_inventory.
INVENTORY_PURPOSES = (LINE_ADD, QTY_CHANGE, LINE_DELETE, OPENING_PURPOSE, ALLOCATION_PURPOSE)
CASH_PURPOSES = (CASH_PURPOSE, RECEIPT_CASH_PURPOSE)

# These carry what a role that reads Pendings may not read where it belongs (a log entry, a record
# sent over a Connection), so a service's stays at the column's level, 0: an admin's to see.
ADMIN_ONLY_PURPOSES = (LOG_WRITE_PURPOSE, BUNDLE_OUT_PURPOSE)

# The item.quantity buckets a Pending moves. 'allocated' is here because a salesperson's
# allocation is a movement like any other — entered, never derived (Bill, 2026-09-19) — and it
# must reach available the same way. No save of the item writes one (products ItemBehaviour).
STOCK_BUCKETS = ('on_so', 'on_po', 'on_wo', 'on_qt', 'on_in', 'on_rc', 'on_hand', 'in_process', 'allocated')


from apps.core.services.door import Refused  # noqa: E402 — door imports models lazily


class LayerLocked(Refused):
    """The item or layer another save is moving is locked.

    A pending catches it and waits for celery, item and all. Anywhere else it is the
    door's answer: 409, a coached retry, not a wait behind someone else's transaction
    (defect B-6, 2026-09-23).
    """

    def __init__(self, layer_id=None, *, item_id=None):
        super().__init__(409, 'layer_locked',
                         'That item is being updated by another save; try again in a moment.',
                         {'item_id': item_id, 'layer_id': layer_id})


class Pending(CoreModel):
    """Ephemeral queue / staging record (CoreModel only).

    Lightweight by design: no refs/prefs overhead. ``metadata`` holds only
    what happened to the record after it was made (incremental_apply). ``comments`` (from
    CoreModel) is the standard ``comments.<channel>`` list, ``process`` only: the readable audit line (a cash
    application names its cash and its document there — Bill, 2026-09-25).

    EVERY Pending record tries to apply itself on save. This is the
    universal behavior — not specific to inventory. On save, new records
    call try_apply() which dispatches based on model_name/purpose to
    the appropriate apply method. If the target record is locked or the
    purpose has no immediate-apply handler yet, the record stays
    unprocessed (dt_processed=0) for celery to pick up later.

    To add a new apply handler:
    1. Add the purpose to PURPOSES above
    2. Add a dispatch branch in try_apply()
    3. Write the _apply_xxx() method
    """
    # Canonical model identifier
    model_name = models.CharField(max_length=255, blank=True, null=True)
    record_id = models.CharField(max_length=255, blank=True, null=True, db_index=True)
    name = models.CharField(max_length=120, blank=True, null=True)
    dt_processed = models.BigIntegerField(default=0, db_index=True)
    sequence = models.PositiveIntegerField(default=0, help_text="Order within a connection. 0 = unordered.")
    attempts = models.PositiveIntegerField(default=0)
    changes = models.JSONField(default=dict, blank=True)
    # What has happened to this Pending since it was made — never its inputs (config) nor
    # its change (changes). incremental_apply: [{dt, qty, unit_cost, layer_id,
    # source_pending_id, gl_journal_ids, variance}] when only part could apply
    # (Bill, 2026-09-21); remaining = the change's qty − Σ incremental_apply.qty.
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        db_table = 'pending'
        indexes = [
            models.Index(fields=['model_name']),
            models.Index(fields=['record_id']),
            models.Index(fields=['dt_processed']),
        ]
        constraints = [
            # A gateway event moves money once: a retried webhook, or the charge's own
            # answer arriving beside its webhook, cannot write a second effect (plan §11.6b).
            # A multi-application event carries one id per effect (<event>:<n>).
            models.UniqueConstraint(
                KT('changes__gateway_event_id'),
                condition=models.Q(changes__has_key='gateway_event_id'),
                name='uniq_pending_gateway_event',
            ),
            # One open links-refresh entry per record: a second change merges into it
            # (links_sync.enqueue), so two saves at once cannot stack two.
            models.UniqueConstraint(
                fields=['model_name', 'record_id'],
                condition=models.Q(purpose=LINKS_REFRESH_PURPOSE, dt_processed=0),
                name='uniq_pending_links_refresh_open',
            ),
        ]

    def save(self, *args, **kwargs):
        is_new = self.pk is None
        if self._state.adding and self.purpose not in ADMIN_ONLY_PURPOSES:
            # Services write these past the save door: the level is the one the door gives.
            from apps.core.services.access import new_record_level
            self.security_level = max(self.security_level or 0, new_record_level('pending'))
        super().save(*args, **kwargs)
        if is_new and self.dt_processed == 0:
            self.try_apply()

    def try_apply(self):
        """Try to apply this pending record immediately.

        Called automatically on every new Pending save. Dispatches
        based on model_name/purpose to the appropriate apply method.

        Returns True if applied, False if queued for celery.
        Reasons for False: target locked, no handler for this
        purpose yet, or an error during apply.
        """
        if self.is_processed():
            return True

        # ── Copies to refresh: Alice's sweep does it when load is low, never at save ──
        if self.purpose == LINKS_REFRESH_PURPOSE:
            return False

        # ── A log entry whose first write failed (audit_signals) ────
        if self.purpose == LOG_WRITE_PURPOSE:
            return self._apply_log_write()

        applied = None
        # ── Inventory ────────────────────────────────────────────
        if self.model_name == 'item' and self.purpose in INVENTORY_PURPOSES:
            applied = self._apply_inventory()

        # ── Cash application (AR — Invoice) ───────────────────
        elif self.purpose == CASH_PURPOSE:
            applied = self._apply_cash()

        # ── Cash application (AP — Receipt) ───────────────────
        elif self.purpose == RECEIPT_CASH_PURPOSE:
            applied = self._apply_receipt_cash()

        if applied is False and self.purpose in CASH_PURPOSES:
            # Queued, not applied: the Pending still says which cash and which document, so a
            # stuck one is readable (the applier writes the 'applied' line when it lands).
            from apps.transactions.services.cash.cash_pending import note_application
            note_application(self, 'queued')
        if applied is False and self.pk:
            # Counted, so a stuck row says how often it was tried (Fable L1 M-8).
            type(self).objects.filter(pk=self.pk).update(attempts=models.F('attempts') + 1)

        if applied is not None:
            # Every cash and inventory event, checked once it commits (BALANCE_EVENT_LOG).
            # One line per event: a record another trigger applied was logged there.
            if not getattr(self, '_applied_elsewhere', False):
                from apps.core.services.balance_checker import log_balance_event
                log_balance_event(self, applied)
            return applied

        # sync-bundle-out is applied by its celery processor. ledger-sync is written processed, with
        # the ledger it records (ledger_balance.on_invoice_save).
        return False

    def _apply_inventory(self):
        """Apply inventory quantity deltas to the target Item.

        Uses select_for_update(nowait=True). If the item is locked
        (database row lock or OperationalError), returns False and
        leaves this record for celery.
        """
        from django.db import transaction as db_transaction, OperationalError
        from decimal import Decimal
        from apps.products.models import Item

        item_id = int(self.record_id) if self.record_id else None
        if not item_id:
            return False

        data = self.changes if isinstance(self.changes, dict) else (self.config or {})
        if not data:
            return False

        try:
            with db_transaction.atomic():
                # Buckets and layers are running totals: apply once. This copy may have been
                # loaded before another trigger applied the record (G9), so read the row
                # under a lock; a holder is mid-apply and the next drain sees it done.
                applied_at = type(self).objects.select_for_update(nowait=True).filter(
                    pk=self.pk).values_list('dt_processed', flat=True).first()
                if applied_at:
                    self.dt_processed = applied_at
                    self._applied_elsewhere = True
                    return True

                try:
                    item = Item.objects.select_for_update(nowait=True).get(pk=item_id)
                except Item.DoesNotExist:
                    logger.warning(f"Pending {self.pk}: Item {item_id} not found")
                    return False

                quantity = item.quantity or {}
                self._note_count_book(item_id, quantity)

                # Apply deltas from the pending data.
                for field in STOCK_BUCKETS:
                    delta = data.get(field, 0) or 0
                    if delta:
                        current = Decimal(str(quantity.get(field, 0) or 0))
                        quantity[field] = float(current + Decimal(str(delta)))

                # Recompute available
                alloc = Decimal(str(quantity.get('allocated', 0) or 0))
                quantity['available'] = float(
                    Decimal(str(quantity.get('on_hand', 0) or 0)) - alloc
                )

                # The layer moves with on_hand, in this transaction: both saved, or
                # neither and this record stays unprocessed (Bill, 2026-09-21).
                self._apply_layer(item_id, data)

                Item.objects.filter(pk=item_id).update(quantity=quantity)
                self._record_line_event()
                # changes and config carry what the layers gave (consumed), written by the
                # apply: saved with the mark, or lost (Fable §16c.5).
                self.mark_processed(save=False)
                self.save(update_fields=['dt_processed', 'changes', 'config', 'dt_modified', 'version'])

            logger.debug(f"Pending {self.pk} applied to item {item_id}")
            return True

        except (OperationalError, LayerLocked):
            # Row locked — celery will pick this up
            logger.debug(f"Pending {self.pk}: Item {item_id} or its layer locked, queued for celery")
            return False

    def incremental_remaining(self, key):
        """What is still to apply: ``changes[key]`` − Σ ``metadata.incremental_apply[].qty``.

        The Pending's own quantity never changes; partial applies are recorded beside it.
        """
        from decimal import Decimal
        changes = self.changes if isinstance(self.changes, dict) else {}
        meta = self.metadata if isinstance(self.metadata, dict) else {}
        done = sum((Decimal(str(e.get('qty', 0) or 0)) for e in meta.get('incremental_apply') or []
                    if isinstance(e, dict)), Decimal('0'))
        return Decimal(str(changes.get(key, 0) or 0)) - done

    def _apply_layer(self, item_id, data):
        """Move the layer this pending names by the pending's on_hand.

        Bill, 2026-09-21: *"Layers must change with items."* A pending that moves on_hand
        carries its layer in ``changes['layer']``: ``{'layer_id': n}`` to change the one a
        line already has, or ``{'create': {...}, 'line_id': n}`` to land new goods in a new
        layer and point the receipt line at it (no ``line_id`` for an opening balance). Anything that cannot be done raises, so
        the item's change rolls back with it.

        Receipts carry a layer today. Invoices issuing from layers, workorder
        completions and adjustments join next; until then a pending without a layer
        moves the item alone.
        """
        from decimal import Decimal
        from django.core.exceptions import ValidationError

        spec = data.get('layer')
        on_hand = Decimal(str(data.get('on_hand', 0) or 0))
        config = self.config if isinstance(self.config, dict) else {}
        source_type = config.get('source_type') or ''
        if isinstance(spec, list):
            return self._apply_line_specs(item_id, spec, data, config)
        if source_type == 'receipt' and on_hand and not spec:
            raise ValidationError({'layer': f'Pending {self.pk} moves on_hand by {on_hand} '
                                            'for a receipt and names no layer'})
        if on_hand < 0 and not spec:
            # Layers follow every decrease (Bill, 2026-09-26): one that names no layer is
            # consumed by the item's costing method.
            return self._apply_line_specs(item_id, [{'consume': float(-on_hand)}], data, config)
        from apps.products.models.inventory_layer import InventoryLayer, InventoryMovement
        from apps.products.services.inventory.inventory_layers import create_layer, recalc_average_cost

        if isinstance(spec, dict) and spec.get('recost'):
            # The one change to a layer's cost: its own unjournalized receipt line was corrected.
            return self._recost_received_layer(item_id, spec, data)
        if not spec or not on_hand:
            return

        if spec.get('layer_id'):
            # A layer's quantity moves only from its own receipt line, until that receipt is
            # journalized (readme 108, "Amendment confirmed", Bill 2026-11-11 — replaces the
            # 2026-09-28 "a received receipt line cannot be edited"). The line's save coaches a
            # reduction past what the layer holds (receipt_line.py); this is the backstop.
            return self._move_received_layer(item_id, spec['layer_id'], on_hand, data)

        create = spec.get('create') or {}
        if on_hand <= 0:
            raise ValidationError({'layer': f'Pending {self.pk} would create a layer '
                                            f'holding {on_hand}'})
        # The one place a layer's cost is read: the receipt line's totals, which the writer computed
        # before writing (line_door._write_after_totals): the discounted
        # unit plus its share of the receipt's charges (Bill, 2026-11-11, R1/R3). An opening
        # balance has no line and takes the unit cost it names.
        landed = {}
        if spec.get('line_id'):
            from apps.transactions.models import ReceiptLine
            from apps.transactions.services.pricing.totals_compute import landed_layer_cost
            line = ReceiptLine.objects.filter(pk=spec['line_id']).first()
            landed = (line and landed_layer_cost(line.totals, (line.quantity or {}).get('active'))) or {}
        layer = create_layer(
            item_id,
            create['warehouse_id'],
            on_hand,
            Decimal(str(landed.get('unit_po', create.get('unit_cost')) or 0)),
            freight=Decimal(str(landed.get('freight', 0))),
            duty=Decimal(str(landed.get('duty', 0))),
            handling=Decimal(str(landed.get('handling', 0))),
            vat=Decimal(str(landed.get('vat', 0))),
            parent_model=create.get('parent_model', ''),
            parent_id=create.get('parent_id'),
            lot=create.get('lot', ''),
            serial_batch=create.get('serial_batch', ''),
            reason=str(data.get('reason') or 'Receipt')[:120],
        )
        if not spec.get('line_id'):
            return                      # an opening balance: no line to point at the layer
        from apps.transactions.models import ReceiptLine
        # .update(): the line's own save would run its signals again inside this apply.
        if not ReceiptLine.objects.filter(pk=spec.get('line_id')).update(inventory_layer=layer):
            raise ValidationError({'layer': f"receipt line {spec.get('line_id')} not found "
                                            f"for layer {layer.pk}"})
        # Goods shipped before they were received: the receipt fills those shortages first, and its
        # journal trues up their cost (Bill, 2026-11-02).
        from apps.products.services.inventory.inventory_layers import fill_deficits
        fill_deficits(layer, parent_model='receiptline', parent_id=spec['line_id'])

    def _note_count_book(self, item_id, quantity):
        """A count's book was taken when the line was saved; if stock moved before this apply,
        the counter's number still wins and the move is on the record (§16a.10)."""
        config = self.config if isinstance(self.config, dict) else {}
        event = config.get('event')
        if not (isinstance(event, dict) and event.get('kind') == 'count' and 'book' in event):
            return
        from decimal import Decimal
        now = Decimal(str(quantity.get('on_hand') or 0))
        event['book_now'] = float(now)
        event['moved_during_count'] = float(now) != float(event['book'])
        self.config = config

    def _open_deficit(self, item_id, qty, *, reason: str):
        """The shelf is short by qty: an open deficit Pending says so until stock settles it."""
        from decimal import Decimal
        from apps.products.services.inventory.inventory_layers import _get_item_avg_cost
        from apps.products.models import Item
        item = Item.objects.get(pk=item_id)
        type(self).objects.create(
            purpose=DEFICIT_PURPOSE, model_name='item', record_id=str(item_id),
            name=f'Short {qty} of {item.ida or item.pk}'[:120],
            changes={'deficit_qty': float(qty), 'unit_cost': float(_get_item_avg_cost(item)),
                     'reason': reason, 'source_pending_id': self.pk},
        )

    def _line_history(self, config):
        """What this Pending's line has already had done to its layers, oldest first."""
        from django.apps import apps as dj_apps
        line_model, line_id = config.get('line_model'), config.get('line_id')
        if not (line_model and line_id):
            return []
        try:
            LineModel = dj_apps.get_model('transactions', line_model)
        except LookupError:
            return []
        line = LineModel.objects.filter(pk=line_id).only('id', 'events').first() \
            if hasattr(LineModel, 'events') else None
        history = []
        for event in (getattr(line, 'events', None) or []):
            consumed = (event or {}).get('consumed') if isinstance(event, dict) else None
            if isinstance(consumed, dict):
                history.append(consumed)
        return history

    def _move_received_layer(self, item_id, layer_id, on_hand, data):
        """A received receipt line's quantity corrected before its receipt is journalized: its one
        layer's received moves by the difference, at the layer's own cost, with a receipt movement
        of the difference that the receipt's journal posts (readme 108, "Amendment confirmed")."""
        from decimal import Decimal
        from django.core.exceptions import ValidationError
        from apps.products.models.inventory_layer import InventoryLayer, InventoryMovement
        from apps.products.services.inventory.inventory_layers import fill_deficits, recalc_average_cost
        from apps.transactions.models import ReceiptLine

        layer = InventoryLayer.objects.select_for_update().filter(pk=layer_id).first()
        if layer is None:
            raise ValidationError({'layer': f'Pending {self.pk} names layer {layer_id}, which is gone'})
        line = (ReceiptLine.objects.select_related('receipt').filter(pk=layer.parent_id).first()
                if layer.parent_model == 'receiptline' else None)
        if line is None or line.receipt.dt_journaled:
            raise ValidationError({'layer': f'Pending {self.pk} would change layer {layer_id} by {on_hand}; '
                                            'only an unjournalized receipt line moves its layer. Correct '
                                            'stock with a count workorder.'})
        if layer.remaining_qty() + on_hand < 0:
            raise ValidationError({'layer': f'Pending {self.pk} would take {-on_hand} from layer {layer_id}, '
                                            f'which holds {layer.remaining_qty()}'})
        q = dict(layer.quantity or {})
        q['received'] = float(Decimal(str(q.get('received', 0) or 0)) + on_hand)
        layer.quantity = q
        layer.save(update_fields=['quantity'])
        InventoryMovement.objects.create(
            item_id=item_id, warehouse=layer.warehouse, inventory_layer=layer,
            site_code=layer.warehouse.site_code, movement_type=InventoryMovement.MOVEMENT_RECEIPT,
            quantity=on_hand, reason=str(data.get('reason') or 'line changed')[:120],
            parent_model=layer.parent_model, parent_id=layer.parent_id)
        recalc_average_cost(item_id)
        if on_hand > 0:
            fill_deficits(layer, parent_model='receiptline', parent_id=line.pk)

    def _recost_received_layer(self, item_id, spec, data):
        """A received receipt line's cost corrected before its receipt is journalized (Bill,
        2026-11-25: "Users should be able to change the cost. They are responsible."). The line's
        one layer takes the line's landed cost, read from the line's computed totals with the same
        formula the layer was born with. The receipt's journal values its movements at the layer's
        cost when it posts, so the receipt posts at the corrected cost. Units that already left the
        layer left at the old cost; that difference is the user's GL entry (Bill, 2026-11-13), and
        it is recorded here in the pending and the movement so it can be found."""
        from decimal import Decimal
        from django.core.exceptions import ValidationError
        from apps.products.models.inventory_layer import InventoryLayer, InventoryMovement
        from apps.products.services.inventory.inventory_layers import recalc_average_cost, reoffer_last_cost
        from apps.transactions.models import ReceiptLine
        from apps.transactions.services.pricing.totals_compute import landed_layer_cost

        layer = InventoryLayer.objects.select_for_update().filter(pk=spec.get('layer_id')).first()
        if layer is None:
            raise ValidationError({'layer': f"Pending {self.pk} names layer {spec.get('layer_id')}, which is gone"})
        line = ReceiptLine.objects.select_related('receipt').filter(pk=spec.get('line_id')).first()
        if (line is None or line.inventory_layer_id != layer.pk
                or layer.parent_model != 'receiptline' or layer.parent_id != line.pk):
            raise ValidationError({'layer': f"Pending {self.pk}: layer {layer.pk} is not receipt line "
                                            f"{spec.get('line_id')}'s own"})
        if line.receipt.dt_journaled:
            raise ValidationError({'layer': f'Pending {self.pk} would re-cost layer {layer.pk}; its receipt '
                                            'is journalized. Correct the value with a GL entry.'})
        landed = landed_layer_cost(line.totals, (line.quantity or {}).get('active'))
        if not landed:
            raise ValidationError({'layer': f'Pending {self.pk}: receipt line {line.pk} has no totals to '
                                            f'cost layer {layer.pk} from'})
        cost = dict(layer.cost or {})
        was = float(cost.get('landed') or 0)
        same = all(round(float(cost.get(k) or 0), 4) == round(float(v or 0), 4) for k, v in landed.items())
        cost.update(landed)
        now = round(sum(float(landed.get(k) or 0) for k in ('unit_po', 'freight', 'duty', 'handling', 'vat')), 4)
        cost['landed'] = now
        for snapshot in ('fifo_snapshot', 'lifo_snapshot'):
            if not cost.get(snapshot) or float(cost[snapshot]) == was:
                cost[snapshot] = now
        if same:
            return
        q = layer.quantity or {}
        left = float(Decimal(str(q.get('issued', 0) or 0)) + Decimal(str(q.get('scrapped', 0) or 0)))
        paid_before = (layer.cost or {}).get('unit_po')
        layer.cost = cost
        layer.save(update_fields=['cost'])
        reoffer_last_cost(layer, paid_before)
        recost = {'from': was, 'to': now, 'left_at_old_cost': left,
                  'difference': round(left * (now - was), 2)}
        InventoryMovement.objects.create(
            item_id=item_id, warehouse=layer.warehouse, inventory_layer=layer,
            site_code=layer.warehouse.site_code, movement_type=InventoryMovement.MOVEMENT_ADJUST,
            quantity=0, reason=f'cost changed {was:g} to {now:g}'[:120], metadata={'recost': recost},
            parent_model=layer.parent_model, parent_id=layer.parent_id)
        spec['recost'] = recost
        recalc_average_cost(item_id)

    def _apply_line_specs(self, item_id, specs, data, config):
        """Carry out what the line door decided a line's change does to the layers (plan §16d).

        consume: take by the item's costing method (short → an open deficit).
        give_back: settle the line's own shortfall first, then return to the layers it consumed,
            newest first; anything its history cannot place lands at average cost.
        return: a layer of its own at the item's average cost (Bill, 2026-09-26); when the line credits invoice
            lines (``credits``), layers of its own at the costs those lines took the goods out at, each part in
            proportion (Bill, 2026-12-30, Q884; inventory_layers.split_return), and only what they never took
            at average.
        return_shrink: take the line's return layers back down, newest first.
        What happened is written to changes['consumed'] and the line's event: its cost of goods.
        """
        from decimal import Decimal
        from django.core.exceptions import ValidationError
        from apps.products.services.inventory.inventory_layers import (
            CREDIT, _get_item_avg_cost, consume_by_item_method, create_layer, give_back,
            recalc_average_cost, settle_deficit, split_return)
        from apps.products.models import Item
        from apps.products.models.inventory_layer import InventoryLayer, InventoryMovement

        # The line that caused this apply, by the door's model key; none for an opening (step 6).
        doc_type, doc_id = config.get('line_model') or '', config.get('line_id')
        reason = str(data.get('reason') or self.purpose)[:120]
        live = self._line_history(config)
        layers, cost, short, settled, method = [], Decimal('0'), Decimal('0'), Decimal('0'), None

        def _return_layer(qty, warehouse_id, why, unit=None, flag='return', credit=None):
            nonlocal cost
            if unit is None:
                unit = _get_item_avg_cost(Item.objects.only('id', 'cost').get(pk=item_id))
            layer = create_layer(item_id, warehouse_id, qty, unit, parent_model=doc_type,
                                 parent_id=doc_id, reason=why, recalc=False,
                                 movement_metadata={CREDIT: credit} if credit else None)
            layers.append({'layer_id': layer.pk, 'qty': float(-qty), 'unit_cost': float(unit),
                           flag: True, **({CREDIT: credit} if credit else {})})
            cost -= qty * unit
            return layer

        def _shrink_own(qty, flag):
            """Take the line's own layers (its returns, or what it found) back down, newest first."""
            nonlocal cost
            held: dict = {}
            credits: dict = {}
            for e in (e for h in history for e in (h.get('layers') or []) if e.get(flag)):
                held[e['layer_id']] = held.get(e['layer_id'], Decimal('0')) - Decimal(str(e['qty']))
                if e.get(CREDIT):
                    credits[e['layer_id']] = e[CREDIT]
            for layer_id in sorted(held, reverse=True):
                if qty <= 0:
                    break
                layer = InventoryLayer.objects.select_for_update(nowait=True).get(pk=layer_id)
                take = min(held[layer_id], Decimal(str(layer.remaining_qty())), qty)
                if take <= 0:
                    continue
                # A layer's received quantity is fixed (Bill, 2026-09-28): taking back what this line
                # found or returned is an issue from that layer, one movement of its own.
                layer.mark_issue(take)
                layer.save(update_fields=['quantity', 'dt_modified', 'version'])
                # A return that credited an invoice line, taken back, is no longer that line's credit.
                credit = credits.get(layer_id)
                InventoryMovement.objects.create(
                    item_id=item_id, warehouse=layer.warehouse, inventory_layer=layer,
                    site_code=layer.warehouse.site_code, movement_type=InventoryMovement.MOVEMENT_ISSUE,
                    quantity=-take, reason=f'{flag} taken back'[:120],
                    parent_model=doc_type, parent_id=doc_id, **({'metadata': {CREDIT: credit}} if credit else {}))
                unit = Decimal(str((layer.cost or {}).get('landed') or 0))
                layers.append({'layer_id': layer_id, 'qty': float(take), 'unit_cost': float(unit), flag: True,
                               **({CREDIT: credit} if credit else {})})
                cost += take * unit
                qty -= take
            return qty

        def _take_back(qty, layer_id):
            """Exactly what this line put in a layer comes off it, or nothing is changed."""
            nonlocal cost
            layer = InventoryLayer.objects.select_for_update(nowait=True).select_related('warehouse').get(pk=layer_id)
            if Decimal(str(layer.remaining_qty())) < qty:
                raise ValidationError({'layer': f'Pending {self.pk} would take {qty} back off layer {layer_id}, which holds '
                                                f'{layer.remaining_qty()}'})
            layer.mark_issue(qty)
            layer.save(update_fields=['quantity', 'dt_modified', 'version'])
            InventoryMovement.objects.create(
                item_id=item_id, warehouse=layer.warehouse, inventory_layer=layer, site_code=layer.warehouse.site_code,
                movement_type=InventoryMovement.MOVEMENT_ISSUE, quantity=-qty, reason=reason, parent_model=doc_type, parent_id=doc_id)
            unit = Decimal(str((layer.cost or {}).get('landed') or 0))
            layers.append({'layer_id': layer_id, 'qty': float(qty), 'unit_cost': float(unit)})
            cost += qty * unit

        for spec in specs:
            # The line as it stands, or — deleted before this applied — the history it carried.
            history = live or spec.get('history') or []
            if spec.get('consume') and spec.get('layer_id'):
                # A count names the layer it counted: missing stock comes off that layer first.
                qty = Decimal(str(spec['consume']))
                layer = InventoryLayer.objects.select_for_update(nowait=True).select_related(
                    'warehouse').filter(pk=spec['layer_id'], item_id=item_id).first()
                if layer is not None:
                    take = min(Decimal(str(layer.remaining_qty())), qty)
                    if take > 0:
                        layer.mark_issue(take)
                        layer.save(update_fields=['quantity'])
                        # Every change to a layer is a movement: the inventory journal's line
                        # (a subassembly used from the layer its build made was missing one).
                        InventoryMovement.objects.create(
                            item_id=item_id, warehouse=layer.warehouse, inventory_layer=layer,
                            site_code=layer.warehouse.site_code,
                            movement_type=InventoryMovement.MOVEMENT_ISSUE, quantity=-take,
                            reason=reason, parent_model=doc_type, parent_id=doc_id)
                        unit = Decimal(str((layer.cost or {}).get('landed') or 0))
                        layers.append({'layer_id': layer.pk, 'qty': float(take), 'unit_cost': float(unit)})
                        cost += take * unit
                        qty -= take
                spec = {**spec, 'consume': float(qty), 'layer_id': None}
            if spec.get('undo'):
                # A workorder that ends: each layer this line moved goes back as it was (services/ended.py).
                if spec['undo']['short']:
                    settled += Decimal(str(spec['undo']['short']))
                    settle_deficit(item_id, settled, source_pending_id=self.pk)
                for held in spec['undo']['layers']:
                    qty = Decimal(str(held['qty']))
                    if qty < 0:
                        _take_back(-qty, held['layer_id'])
                        continue
                    g = give_back(item_id, [held], qty, reason=reason, parent_model=doc_type, parent_id=doc_id)
                    if g['unplaced']:
                        raise ValidationError({'layer': f"Pending {self.pk} would give {qty} back to layer {held['layer_id']}, which is gone"})
                    layers += g['layers']
                    cost += Decimal(str(g['cost']))
            elif spec.get('found') or spec.get('build'):
                # Found stock (a count) or a made item (a build's + line): a layer of the line's
                # own at the unit cost the door worked out — for a build, what its parts consumed.
                flag = 'found' if spec.get('found') else 'build'
                layer = _return_layer(Decimal(str(spec[flag])), spec['warehouse_id'],
                                      'Found in count' if flag == 'found' else 'Built',
                                      unit=Decimal(str(spec.get('unit_cost') or 0)), flag=flag)
                if spec.get('takes_over'):
                    # The same goods at a new cost: their lot, serial batch and receipt go with them. The movement stays
                    # this line's, which is how each document's journal finds its own.
                    was = InventoryLayer.objects.get(pk=spec['takes_over'], item_id=item_id)
                    layer.lot, layer.serial_batch = was.lot, was.serial_batch
                    if was.parent_model == 'receiptline':
                        layer.parent_model, layer.parent_id = was.parent_model, was.parent_id
                    layer.save(update_fields=['lot', 'serial_batch', 'parent_model', 'parent_id'])
                if config.get('line_model') == 'workorderline' and doc_id:
                    from apps.transactions.models import WorkOrderLine
                    # .update(): the line's own save would run its door again inside this apply.
                    WorkOrderLine.objects.filter(pk=doc_id).update(inventory_layer=layer)
                if spec.get('fill_short'):
                    # On hand was below 0: what comes in fills the shortages first, as a receipt's does.
                    from apps.products.services.inventory.inventory_layers import fill_deficits
                    layer.refresh_from_db()
                    fill_deficits(layer, parent_model=doc_type, parent_id=doc_id)
            elif spec.get('found_shrink'):
                left = _shrink_own(Decimal(str(spec['found_shrink'])), 'found')
                if left > 0:
                    r = consume_by_item_method(item_id, left, reason=reason, parent_model=doc_type,
                                               parent_id=doc_id, recalc=False)
                    layers += r['layers']
                    cost += Decimal(str(r['cost']))
                    short += Decimal(str(r['short']))
            elif spec.get('consume'):
                r = consume_by_item_method(item_id, Decimal(str(spec['consume'])),
                                           warehouse_id=spec.get('warehouse_id'), reason=reason,
                                           parent_model=doc_type, parent_id=doc_id, recalc=False)
                layers += r['layers']
                cost += Decimal(str(r['cost']))
                short += Decimal(str(r['short']))
                method = r.get('method')
            elif spec.get('give_back'):
                qty = Decimal(str(spec['give_back']))
                open_short = sum((Decimal(str(h.get('short') or 0)) - Decimal(str(h.get('short_settled') or 0))
                                  for h in history), Decimal('0'))
                if open_short > 0:
                    take = min(open_short, qty)
                    settle_deficit(item_id, take, source_pending_id=self.pk)
                    settled += take
                    qty -= take
                if qty > 0:
                    taken = [e for h in history for e in (h.get('layers') or [])
                             if not e.get('return') and not e.get('found')]
                    g = give_back(item_id, taken, qty, reason=reason, parent_model=doc_type,
                                  parent_id=doc_id)
                    layers += g['layers']
                    cost += Decimal(str(g['cost']))
                    unplaced = Decimal(str(g['unplaced']))
                    if unplaced > 0:
                        # A line older than its events: its stock comes back at average cost.
                        warehouse = (InventoryLayer.objects.filter(item_id=item_id)
                                     .order_by('-id').values_list('warehouse_id', flat=True).first())
                        if not warehouse:
                            from apps.products.models.warehouse import Warehouse
                            warehouse = Warehouse.objects.filter(is_active=True).order_by('id') \
                                .values_list('id', flat=True).first()
                        _return_layer(unplaced, warehouse, 'given back, no consumption on record')
                        layers[-1]['fallback'] = 'avg'
                        layers[-1].pop('return', None)
            elif spec.get('return'):
                # Worked out here, under the item's lock: what the credited lines still have out.
                parts, rest = split_return(spec.get('credits') or [], Decimal(str(spec['return'])))
                for part in parts:
                    _return_layer(part['qty'], spec['warehouse_id'], 'Return', unit=part['unit_cost'],
                                  credit={'line_id': part['line_id'], 'source': part['source']})
                if rest > 0:
                    _return_layer(rest, spec['warehouse_id'], 'Return')
            elif spec.get('return_shrink'):
                qty = _shrink_own(Decimal(str(spec['return_shrink'])), 'return')
                if qty > 0:
                    # The return's layer has been sold from: the rest leaves by costing method.
                    r = consume_by_item_method(item_id, qty, reason=reason, parent_model=doc_type,
                                               parent_id=doc_id, recalc=False)
                    layers += r['layers']
                    cost += Decimal(str(r['cost']))
                    short += Decimal(str(r['short']))

        recalc_average_cost(item_id)
        consumed = {'layers': layers, 'cost': float(cost), 'short': float(short),
                    'short_settled': float(settled)}
        if method:
            consumed['method'] = method
        data['consumed'] = consumed
        self.changes = data
        event = config.get('event')
        if isinstance(event, dict):
            event['consumed'] = consumed
            self.config = config

    def _record_line_event(self):
        """Append this pending's event to the record it belongs to, in the same
        transaction that moved the money or the stock.

        Bill, 2026-09-20: *"all changes in cash and inventory should be posted via
        pending records... They generate a pending record each for 3 and 7. They get
        applied by the standard behavior."* So the movement and the record of it are one
        apply under one lock — two people completing at the same instant serialize, and
        neither can clobber the other's event.

        The event's ``id`` makes it idempotent: a re-apply finds it already there.
        """
        from django.apps import apps as dj_apps

        config = self.config if isinstance(self.config, dict) else {}
        event = config.get('event')
        # A line for an inventory movement, a document for a cash application — the same
        # array, the same append, whichever record the event belongs to.
        line_model = config.get('event_model') or config.get('line_model')
        line_id = config.get('event_record_id') or config.get('line_id')
        if not (isinstance(event, dict) and line_model and line_id):
            return

        try:
            LineModel = dj_apps.get_model('transactions', line_model)
        except LookupError:
            logger.warning("Pending %s: unknown line model %s", self.pk, line_model)
            return

        line = LineModel.objects.select_for_update().filter(pk=line_id).first()
        if line is None:
            logger.warning("Pending %s: %s #%s not found for its event", self.pk, line_model, line_id)
            return

        events = list(line.events or []) if hasattr(line, 'events') else None
        if events is None:
            logger.warning("Pending %s: %s has no events field", self.pk, line_model)
            return
        if any(isinstance(e, dict) and e.get('id') == event.get('id') for e in events):
            return                      # already recorded — an apply can run twice safely

        events.append(event)
        line.events = events
        # A line recomputes its remaining from its events on save; a document has no
        # quantity to recompute, so it saves the array alone.
        fields = ['events', 'dt_modified', 'version']
        if hasattr(line, 'quantity'):
            fields = ['events', 'quantity', 'status', 'dt_modified', 'version']
        line.save(update_fields=fields)

    def _apply_cash(self):
        """Apply cash to invoice (AR). Delegates to cash_pending service.

        Queued only when a row is locked (the applier answers False; the drain retries). Any
        other failure raises (Axiom 6, Fable fix #8): swallowed, it left the application
        pending, counted against the cash by _committed, while no money had moved.
        """
        from apps.transactions.services.cash.cash_pending import apply_cash_pending
        try:
            return apply_cash_pending(self)
        except OperationalError:
            logger.info("Pending %s: cash or invoice locked, queued for the drain", self.pk)
            return False
        except Exception:
            logger.error("Pending %s: cash apply failed", self.pk, exc_info=True)
            raise

    def _apply_receipt_cash(self):
        """Apply cash to receipt (AP) — the same rule as AR."""
        from apps.transactions.services.cash.cash_pending_receipt import apply_receipt_cash_pending
        try:
            return apply_receipt_cash_pending(self)
        except OperationalError:
            logger.info("Pending %s: cash or receipt locked, queued for the drain", self.pk)
            return False
        except Exception:
            logger.error("Pending %s: receipt cash apply failed", self.pk, exc_info=True)
            raise

    @classmethod
    def queue_log_write(cls, entry: dict) -> None:
        """A Log entry that could not be written now (Bill, 2026-10-28: the save stands; make a
        pending to apply to the log). entry = Log.write's arguments: purpose, action, user,
        model_name, record_id, name, changes, details, refs (who was responsible, captured at
        the time).
        Saving tries it once more; the hourly drain (apps.sync process_pending) retries after."""
        try:
            with transaction.atomic():
                cls.objects.create(purpose=LOG_WRITE_PURPOSE, model_name='log',
                                   record_id=str(entry.get('record_id') or ''), changes=entry)
        except Exception:
            logger.error("Could not queue log entry %s", entry, exc_info=True)

    def _apply_log_write(self) -> bool:
        from apps.core.models.log import Log
        e = self.changes if isinstance(self.changes, dict) else {}
        try:
            Log.write(e['purpose'], e.get('action', ''), user=e.get('user'),
                      model_name=e.get('model_name', ''), record_id=e.get('record_id'),
                      name=e.get('name', ''), changes=e.get('changes'),
                      details=e.get('details'), refs=e.get('refs'))
        except Exception:
            logger.error("Pending %s: log write failed again", self.pk, exc_info=True)
            if self.pk:
                type(self).objects.filter(pk=self.pk).update(attempts=models.F('attempts') + 1)
            return False
        self.mark_processed(save=bool(self.pk))
        return True

    def mark_processed(self, save: bool = True):
        if self.dt_processed == 0:
            self.dt_processed = int(timezone.now().timestamp() * 1000)
            if save:
                self.save(update_fields=['dt_processed', 'dt_modified', 'version'])
        return self.dt_processed

    def is_processed(self):
        return self.dt_processed > 0

    def __str__(self):
        return f"{self.model_name}:{self.record_id} (processed={self.is_processed()})"