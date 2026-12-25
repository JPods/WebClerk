"""Stored list layouts lose the columns that name nothing a record carries (S2-003, review change 3).

A list's filter box sends its column's own path. These columns name no leaf of their model, or a
leaf in no role's list, so they showed no value, and a filter typed under one is now refused by
name. layouts.json and the bundles carry the same.
"""
from django.db import migrations

LINES = ('order_line', 'invoice_line', 'purchase_line', 'quote_line', 'receipt_line',
         'requisition_line', 'workorder_line')
DROP = {
    'item': {'quantity.committed', 'quantity.on_order'},
    'inventory_layer': {'parent_id', 'parent_model'},
    **{model: {'quantity.ordered'} for model in LINES},
    **{model: {'company.email', 'company.phone'} for model in ('order', 'invoice', 'purchase', 'workorder')},
}


def _name(column):
    return column.get('field') if isinstance(column, dict) else column


def pruned(model_key, layout) -> bool:
    """Drop the columns from every list of one layout, in place; True when any went."""
    drop = DROP.get(model_key)
    lists = layout.get('list') if isinstance(layout, dict) else None
    if not drop or not lists:
        return False
    holders = ([(layout, 'list')] if isinstance(lists, list)
               else [(part, 'columns') for part in lists.values() if isinstance(part, dict)])
    changed = False
    for holder, key in holders:
        columns = holder.get(key)
        if isinstance(columns, list) and any(_name(c) in drop for c in columns):
            holder[key] = [c for c in columns if _name(c) not in drop]
            changed = True
    return changed


def forward(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for setting in Setting.objects.filter(purpose='wc:model', parent_model__in=list(DROP)):
        config = setting.config or {}
        if pruned(setting.parent_model, config.get('layout')):
            Setting.objects.filter(pk=setting.pk).update(config=config)


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0103_cleanup_console'),
    ]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
