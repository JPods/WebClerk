"""An item that was received before a receipt kept the last cost takes it now, once (Bill, Q906: "yes, but we only
have demo data so it is not a critical issue").

item.cost.last is "Last receipt unit cost", and as shipped a new line starts from it. Until this release no receipt
wrote it (browser walk 2026-12-31, defect 36), so an item received under the old code still shows the figure it had
before its receipts. A receipt saved from now on offers its price; this does the same for the newest receipt of each
item that still stands, by the same reading and the same writer the running code uses
(inventory_layers.receipt_layers' order, newest_standing, offer_last_cost): the item's last cost becomes the price
paid on that layer (its unit after the line's discount), and the layer keeps the figure written over
(cost.last_before), so ending that receipt later gives it back, as for a receipt saved today.

Left alone: an item with no receipt standing (never received, or every receipt of it canceled or deleted), and an
item whose newest standing receipt has already offered (a second run finds nothing to do). Nothing else is read or
written: no layer's quantity or cost of goods, no average, no journal row. The models are the ones of this point
in history, and the rows are written by queryset update, so no save of ours runs.

An item whose last cost already is that receipt's price, as a number or as the text the demo keeps ("8.97"), is
not written, printed or counted; its layer still keeps the figure, because that is what says the receipt has offered:
without it the item's next stock change would offer again and write over a figure typed since.

Each item changed is printed with its ida, the figure it had and the one it has, and then the count.

Backwards nothing goes: which figures were a person's own cannot be told from those this wrote.
"""
from django.db import migrations

RECEIVED_BY = 'receiptline'


def offer(apps, schema_editor):
    from apps.products.services.inventory.inventory_layers import _is, _paid, newest_standing, offer_last_cost, LAST_BEFORE
    Item = apps.get_model('products', 'Item')
    Layer = apps.get_model('products', 'InventoryLayer')
    by_item = {}
    for layer in Layer.objects.filter(parent_model=RECEIVED_BY).order_by('-pk').only('id', 'item_id', 'quantity', 'cost'):
        by_item.setdefault(layer.item_id, []).append(layer)                 # newest first, as receipt_layers reads them
    changed = 0
    for item in Item.objects.filter(pk__in=list(by_item)).order_by('pk').only('id', 'ida', 'cost'):
        layer = newest_standing(by_item[item.pk])
        if layer is None or LAST_BEFORE in (layer.cost or {}):
            continue
        cost = dict(item.cost) if isinstance(item.cost, dict) else {}
        was = cost.get('last')
        same = _is(was, _paid(layer))               # as the running code compares: "8.97" kept as text is 8.97
        offer_last_cost(layer, cost)                # the layer keeps what was there either way: it has offered (Q907)
        if same:
            continue                                # already that receipt's price: the item's row is left as it is
        Item.objects.filter(pk=item.pk).update(cost=cost)
        changed += 1
        print(f"\n  item {item.ida or item.pk}: last cost {was if was is not None else 'none'} -> {cost['last']:g} "
              f"(receipt layer {layer.pk}, {_paid(layer):f} paid)", end='')
    print(f"\n  {changed} item{'' if changed == 1 else 's'} took the last cost of the newest receipt that stands", end='')


class Migration(migrations.Migration):

    dependencies = [('products', '0035_rows_the_server_writes_are_read')]

    operations = [migrations.RunPython(offer, migrations.RunPython.noop)]
