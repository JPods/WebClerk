"""The products' code hooks (core/services/behaviours.py)."""
from decimal import Decimal, InvalidOperation

from apps.core.models.pending import STOCK_BUCKETS
from apps.core.services.behaviours import HookContext, ModelBehaviour, register
from apps.core.services.door import Refused


def _same_figure(a, b) -> bool:
    """One number, however it was sent (7, 7.0, "7"); nothing recorded is zero."""
    try:
        return Decimal(str(a or 0)) == Decimal(str(b or 0))
    except InvalidOperation:
        return a == b


def _stock_is_moved_not_typed(ctx: HookContext) -> None:
    """The stock buckets and the average cost are what the Pendings and the layers add up to.
    The stock services write them past the door, each with the Pending that explains the change;
    a save of the item, whoever sends it, may not (Bill, 2026-12-17, Q306)."""
    changed = []
    for field, leaves in (('quantity', STOCK_BUCKETS + ('available',)), ('cost', ('avg',))):
        was, now = ctx.was.get(field), getattr(ctx.obj, field)
        was, now = (v if isinstance(v, dict) else {} for v in (was, now))
        for leaf in leaves:
            if not _same_figure(was.get(leaf), now.get(leaf)):
                changed.append(f'{field}.{leaf}')
            elif leaf in was and leaf in now:
                now[leaf] = was[leaf]           # an echo sent as text leaves the stored number
    if changed:
        raise Refused(409, 'stock_changes_with_movements',
                      f"Nothing was saved: {', '.join(changed)} cannot be typed on the item. Stock moves "
                      "through a receipt, an invoice, a count workorder (an inventory adjustment) or an "
                      "allocation, and the average cost follows the receipts; each records what "
                      "explains the change. To give an item a cost before its first receipt, set "
                      "cost.standard. If you did not change these figures, stock moved while the "
                      "item was open: reload it and make your change again.", {'fields': changed})


class ItemBehaviour(ModelBehaviour):
    """An item's stock figures are moved, never typed (_stock_is_moved_not_typed).

    Time is not stock: an item with purpose time-tracking is never tracked (Bill, 2026-12-17:
    "all time-tracking purpose should be non-stocking"). Set, not refused, and said when the
    save asked for something else.

    `_reason` is why a cost on the item was changed by hand, in the person's words: asked for, never required
    (Bill, 2026-12-31, Q908). It is kept with the change (services/cost_by_hand.py) and is no field."""

    SIGNALS = {'_reason': str}

    def before_save(self, ctx: HookContext) -> None:
        _stock_is_moved_not_typed(ctx)
        item = ctx.obj
        if item.purpose != 'time-tracking' or item.is_not_tracked:
            return
        item.is_not_tracked = True
        if ctx.is_update:
            ctx.messages.append('A time-tracking item holds no stock: flags.not_tracked is on.')


class SerialBehaviour(ModelBehaviour):
    """A serial is born with its number under its item (a value link: a serial outlives its item),
    and under the purchase or vendor it came from (2026-11-30; serial_receive.receive_unit)."""
    NEW_REQUIRES = ('serial_ida',)
    VALUE_PARENTS = {'item_id': 'item'}


class BillOfMaterialBehaviour(ModelBehaviour):
    NEW_REQUIRES = ('parent_item_id', 'child_item_id')


class ItemXrefBehaviour(ModelBehaviour):
    NEW_REQUIRES = ('item_id', 'source', 'external_sku')


class CatalogLineBehaviour(ModelBehaviour):
    """A catalog line prices one item, or the items its scope covers (Bill, 2026-10-22).

    `new` saves the line empty under its catalog; the save that fills it must name an item
    or a non-empty scope (all_items, categories, vendors). A line naming neither prices
    nothing, so it is refused with what to send.
    """
    NEW_REQUIRES = ('catalog_id',)

    def before_save(self, ctx: HookContext) -> None:
        line = ctx.obj
        if (line.config or {}).get('is_new'):
            return
        from pydantic import ValidationError
        from apps.products.models.catalog_line_pydantic import CatalogLineScope
        try:
            scope = CatalogLineScope.model_validate(line.scope or {})
        except ValidationError as e:
            raise Refused(400, 'invalid_scope',
                          'A catalog line\'s scope is {all_items: true|false, categories: '
                          '[category], vendors: [vendor id]}.', [str(e)])
        if line.item_id is None and not scope.names_something():
            raise Refused(400, 'catalog_line_covers_nothing',
                          'A catalog line prices an item, or the items its scope covers. Name '
                          'an item, or set scope: all_items true, categories, or vendors.',
                          ['item', 'scope'])


class InventoryLayerBehaviour(ModelBehaviour):
    """A layer's quantity and cost are what the ledger's inventory is checked against (GL
    inventory = the layers). They change only with the stock: through the layer's receipt line,
    a count, or the Pending applier, each of which writes the movement that explains the change.
    A save of the layer record itself may change its lot or comments, never these."""

    def before_save(self, ctx: HookContext) -> None:
        layer = ctx.obj
        if not getattr(layer, 'pk', None):
            return
        held = type(layer).objects.filter(pk=layer.pk).values('quantity', 'cost').first()
        if held is None:
            return
        # The log of the costs an agent set (cost.log) is no figure: a person clears it by a save,
        # and cost_log.hold lets it only lose entries.
        figures = lambda cost: {k: v for k, v in (cost or {}).items() if k != 'log'}   # noqa: E731
        changed = [name for name in ('quantity', 'cost')
                   if (figures(held[name]) if name == 'cost' else held[name] or {})
                   != (figures(getattr(layer, name)) if name == 'cost' else getattr(layer, name) or {})]
        if changed:
            raise Refused(409, 'layer_changes_with_stock',
                          f"A layer's {' and '.join(changed)} cannot be saved directly. Correct the "
                          "quantity or cost on the layer's receipt line (until the receipt is "
                          "journalized), or use a count workorder; each records the movement that "
                          "explains the change.", {'fields': changed})


def register_products() -> None:
    register('item', ItemBehaviour())
    register('serial', SerialBehaviour())
    register('inventory_layer', InventoryLayerBehaviour())
    register('bill_of_material', BillOfMaterialBehaviour())
    register('item_xref', ItemXrefBehaviour())
    register('catalog_line', CatalogLineBehaviour())
