"""The products' code hooks (core/services/behaviours.py)."""
from apps.core.services.behaviours import HookContext, ModelBehaviour, register
from apps.core.services.door import Refused


class ItemBehaviour(ModelBehaviour):
    """Time is not stock: an item with purpose time-tracking is never tracked (Bill, 2026-12-17:
    "all time-tracking purpose should be non-stocking"). Set, not refused, and said when the
    save asked for something else."""

    def before_save(self, ctx: HookContext) -> None:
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
        changed = [name for name in ('quantity', 'cost') if (held[name] or {}) != (getattr(layer, name) or {})]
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
