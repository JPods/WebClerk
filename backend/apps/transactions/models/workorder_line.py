from decimal import Decimal

from django.db import models
from .base_line_model import BaseExecLineModel, EVENTS_HELP, default_events

#: How stock found at 0 is given its cost (item~value_found, found_stock_cost.py).
VALUE = 'accounting or an admin opens the item and chooses Workflow, Value Found Stock.'
REVALUE = ('stock found at 0 is valued on its item (accounting or an admin: Workflow, Value Found Stock); for any '
           'other cost, adjust the stock out, then in again with the right cost.')


class WorkOrderLine(BaseExecLineModel):
    """A line of work: what to produce, or what to count.

    Bill, 2026-09-20: *"I think I like it better as an object array for each change."*

    A document line is something a person sends to someone — a quote line, an invoice
    line, a receipt line. A change event is not sent anywhere: it is what happened to
    this line. So the events live on the line, in ``events[]``, the way item.py keeps
    its price history.

    Every event is written by the pending applier, never by the request: one apply moves
    the buckets and appends the event under the same lock, so two people completing 3 and
    7 units at the same instant produce two pendings that serialize, and neither can
    clobber the other's event.

    An event carries: id (uuid, so an apply is idempotent), kind ('completion' | 'count'),
    dt, by, qty, warehouse, lot, serial, layer_id, unit_cost — and for a count, the book
    figure, what was counted and the variance.
    """
    workorder = models.ForeignKey(
        "transactions.WorkOrder",
        related_name="lines",
        on_delete=models.CASCADE,
        db_column="workorder_id",
        null=True,
        blank=True,
    )
    events = models.JSONField(default=default_events, blank=True, help_text=EVENTS_HELP)
    # Found stock on a count/adjust line lands in a layer of its own, as a receipt line's does.
    inventory_layer = models.ForeignKey(
        "products.InventoryLayer",
        related_name="workorder_lines",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        help_text="Layer created for stock this line found",
    )
    # What an inventory adjustment's line (restate) says the item should be: services/inventory_adjustment.py.
    adjustment = models.JSONField(default=dict, blank=True, help_text="New quantity, new cost, reason and account")

    def __str__(self):
        return f"WorkOrderLine {self.id} on workorder {self.workorder_id}"

    class Meta:
        db_table = "work_order_lines"

    @property
    def parent(self):
        """Alias for the FK to parent transaction (uniform across all line types)."""
        return self.workorder

    @property
    def parent_id_value(self):
        """Raw FK id value for serialization."""
        return self.workorder_id

    def save(self, *args, **kwargs):
        """A count line records the book itself (plan §16a.1/§16c.1): on first save its staged is
        the item's on_hand, whatever the caller sent (the line editors always send staged). After
        that the book never moves: a save that changes it is refused. (Per-warehouse books wait
        for the warehouse review, action 31277.)"""
        from apps.transactions.services.line_door import is_correction
        self._sign_by_type()
        if kwargs.get('update_fields') is None or 'adjustment' in kwargs['update_fields']:
            from apps.transactions.services import inventory_adjustment
            inventory_adjustment.settle(self)
        was = None if self._state.adding else (getattr(self, '_loaded', None) or {}).get('active')
        if self.line_type == 'count' and is_correction(self):
            quantity = dict(self.quantity) if isinstance(self.quantity, dict) else {}
            if self.pk is None:
                quantity['staged'] = self._book()
                self.quantity = quantity
            else:
                loaded = getattr(self, '_loaded', None) or {}
                if 'staged' in loaded and round(float(quantity.get('staged') or 0) - loaded['staged'], 6):
                    from apps.core.services.door import Refused
                    raise Refused(400, 'count_book_fixed',
                                  f"Line {self.pk}'s book ({loaded['staged']}) was taken when it was "
                                  "counted; it does not change. Change the count (active) instead.",
                                  {'line_id': self.pk})
        if is_correction(self) and self._cost_correction() and kwargs.get('update_fields') is not None:
            kwargs['update_fields'] = list({*kwargs['update_fields'], 'cost'})
        super().save(*args, **kwargs)
        if self.line_type == 'build' and (was is None or (was < 0) != (self._direction() < 0)):
            self._turn_parts()
        if self._found_unvalued:
            from apps.products.services.inventory.found_stock_cost import tell_unvalued
            tell_unvalued(self, self._found_unvalued)
            self._found_unvalued = 0.0

    #: What the last save has to tell the person about the cost it gave found stock.
    cost_notes: tuple = ()
    #: How much this save finds that comes in at 0 on live data, for the admins to value (Q797).
    _found_unvalued: float = 0.0

    @staticmethod
    def _found(line_type, active, staged) -> float:
        held = float(active or 0) - (float(staged or 0) if line_type == 'count' else 0.0)
        return round(max(held, 0.0), 6)

    @property
    def found_qty(self) -> float:
        """The stock this count or adjust line added: what it counted above the book, or its plus."""
        from apps.transactions.services.line_door import is_correction
        if not is_correction(self):
            return 0.0
        quantity = self.quantity if isinstance(self.quantity, dict) else {}
        return self._found(self.line_type, quantity.get('active'), quantity.get('staged'))

    def found_cost(self):
        """What found stock is worth when nobody gave a cost: the item's average (Q560). An item with no
        average takes its standard, then any cost it has (resolve_cost), on demo data only: on live data
        it is worth nothing until a person says (Bill, 2026-12-28, Q797: "Yes for the demo data. In real
        data, we should report these to users to clean up.")."""
        from apps.core.services.data_set import is_demo
        from apps.products.services.price_resolver import resolve_cost
        from apps.transactions.models.base_line_model import line_item_id
        worth = resolve_cost(line_item_id(self), basis='avg')
        return worth if worth.basis == 'avg' or is_demo() else None

    def _keep_landed_cost(self, cost, was_found: float) -> None:
        """The cost of found stock is the cost its layer landed at. While any of it is in stock, another
        cost on the line would leave the line and that layer telling two values, whether or not more is
        found in the same save: more found on this line comes in at the line's cost."""
        if not was_found or not self.found_qty:
            return
        held = type(self).objects.filter(pk=self.pk).values_list('cost', flat=True).first() or {}
        if round(float(cost.get('unit') or 0) - float(held.get('unit') or 0), 4):
            from apps.core.services.door import Refused
            raise Refused(409, 'found_cost_fixed',
                          f'Line {self.line_number or self.pk}: this stock is already in at the cost it was found at, '
                          'and a cost typed here does not reach it. More stock found at another cost goes on a new '
                          f'line. To change what is in: {REVALUE}', {'line_id': self.pk})

    def _cost_correction(self) -> bool:
        """Found stock with no unit cost, or a unit cost of 0, is valued at the item's average and the
        person is told (Bill, 2026-12-24, Q560: "The user should be warned that we they entered zero
        and that we are changing it to average"). The cost is put on the line, so the line, its layer
        and the GL agree. With no average see ``found_cost``: on live data the stock is received at 0
        and the admins are told. Missing stock takes its cost from the layers, so its line is given
        none. The words give no figure: a counter may not be shown cost. True when it changed."""
        from apps.transactions.models.base_line_model import line_item_id
        self.cost_notes, self._found_unvalued = (), 0.0
        if not line_item_id(self):
            return False
        cost = self.cost if isinstance(self.cost, dict) else {}
        was = None if self._state.adding else getattr(self, '_loaded', None)
        was_found = self._found(self.line_type, was['active'], was['staged']) if was else 0.0
        more = round(self.found_qty - was_found, 6)
        self._keep_landed_cost(cost, was_found)
        if float(cost.get('unit') or 0) or more <= 0:
            return False
        # Stock this line found earlier is in at 0: what it finds now stands with it, and all of it is
        # given its cost at once. The item's average, put on the line, would not be that layer's cost.
        worth = None if was_found else self.found_cost()
        item = self.item if isinstance(self.item, dict) else {}
        name = item.get('ida_item') or item.get('description') or f'Item {line_item_id(self)}'
        redo = 'adjust them out, then in again with the right cost.'
        if worth is None:
            self._found_unvalued = more
            why = 'This line\'s stock is in at 0 already' if was_found else 'The item has no average cost'
            said = f'{why}, so they are in stock at 0 and the admins are told. To value them: {VALUE}'
        elif worth.basis == 'none':
            said = f'The item has no cost to use, so they are in stock at 0. To value them: {VALUE}'
        elif worth.basis == 'avg':
            said = f"We changed it to the item's average cost. If that is wrong, {redo}"
        else:
            said = f"The item has no average cost, so we changed it to its {worth.basis} cost. If that is wrong, {redo}"
        self.cost_notes = (f'{name}: the unit cost was zero or not given for the {more:g} found. {said}',)
        if worth is None:
            return False
        # Four places, as the average is kept: at two, an average of 0.004 came in at 0 again.
        self.cost = {**cost, 'unit': float(worth.unit), 'precision': max(int(cost.get('precision') or 0), 4)}
        return True

    #: A production line's quantity carries its direction (Bill, 2026-09-26). A build line keeps the sign
    #: typed on it: + makes, − takes back what was made, as a negative invoice takes back a sale (Bill, Q840).
    #: Its parts and scrap move the other way, whatever sign a screen sent: 5 typed on a consume line is −5
    #: under a build of 10, and +5 under a build of −10.
    PARTS = ('consume', 'scrap')

    def _direction(self) -> int:
        """1 when this line's build makes, −1 when it takes back: a build line's own sign, a part's by the
        build line it belongs to (its BOM link, else the workorder's top build line)."""
        if self.line_type == 'build':
            quantity = self.quantity
        else:
            builds = type(self).objects.filter(workorder_id=self.workorder_id, line_type='build').order_by('line_number', 'id')
            linked = self._bom_link().get('parent_line_id')
            quantity = next((b.quantity for b in builds if (
                b.pk == linked if linked else not b._bom_link().get('parent_line_id'))), None)
        return -1 if float((quantity or {}).get('active') or 0) < 0 else 1

    def _bom_link(self) -> dict:
        refs = self.refs if isinstance(self.refs, dict) else {}
        return refs.get('bom') if isinstance(refs.get('bom'), dict) else {}

    def _sign_by_type(self) -> None:
        if self.line_type not in self.PARTS or not isinstance(self.quantity, dict):
            return
        try:
            active = float(self.quantity.get('active') or 0)
        except (TypeError, ValueError):
            return                                      # not a number: normalize_quantity_map reads it as 0
        if active:
            self.quantity = {**self.quantity, 'active': -self._direction() * abs(active)}

    def _turn_parts(self) -> None:
        """A build line new here, or turned from + to − or back, turns the parts that are its own."""
        top = not self._bom_link().get('parent_line_id')
        for part in type(self).objects.filter(workorder_id=self.workorder_id, line_type__in=self.PARTS):
            linked = part._bom_link().get('parent_line_id')
            held = float((part.quantity or {}).get('active') or 0)
            if (linked == self.pk or (top and not linked)) and held and (held > 0) == (self._direction() > 0):
                part._actor = getattr(self, '_actor', None)
                part._by_command = getattr(self, '_by_command', False)
                part.save()

    def _book(self) -> float:
        from apps.products.models import Item
        from apps.transactions.models.base_line_model import line_item_id
        item = Item.objects.filter(pk=line_item_id(self)).only('quantity').first()
        return float(((item.quantity or {}) if item else {}).get('on_hand') or 0)

    @property
    def events_qty(self) -> float:
        """How much this line has had done to it — the sum its remaining is measured against."""
        return round(sum(float((e or {}).get('qty') or 0)
                         for e in (self.events or []) if isinstance(e, dict)), 6)


__all__ = ["WorkOrderLine", "default_events"]
