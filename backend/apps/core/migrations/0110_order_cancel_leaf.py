"""The 'all' access set of an order learns lines.quantity.cancel, and an order line's learns
quantity.cancel. order~complete cuts each open line to what was invoiced and keeps the rest as
quantity.cancel (Bill, 2026-11-30), through the save door as a person's own edit; the leaf was
declared in the schema after the stored sets were written ("a leaf added later is in no list
until someone adds it", Bill, 2026-09-20), so the command answered 403 on an order with open
lines for every role, admin included. The narrowed copies of 'all' get it too (it is no cost).
Roles that name their leaves, a rep among them, are given nothing. Frozen: the leaves are
literals here; the growing is core 0107's own function.
So a set the company named itself is left alone here too, and printed (Q706).
"""
import importlib

from django.db import migrations

NEW_LEAVES = {'order': 'lines.quantity.cancel', 'order_line': 'quantity.cancel'}


def forward(apps, schema_editor):
    growing = importlib.import_module('apps.core.migrations.0107_cost_log_access_leaves')
    Setting = apps.get_model('core', 'Setting')
    for model, leaf in NEW_LEAVES.items():
        for s in Setting.objects.filter(purpose='wc:model', parent_model__iexact=model):
            if not isinstance(s.config, dict):
                continue
            config = growing.grown(s.config, leaf)
            if config != s.config:
                print(f'  core.0110 {model}: {leaf} added to the stored sets')
                growing.say_left_alone('core.0110', model, config, leaf)
                Setting.objects.filter(pk=s.pk).update(config=config)
    from apps.core.services.access import clear_cache
    clear_cache()


class Migration(migrations.Migration):
    dependencies = [('core', '0109_rep_creates_no_invoice')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
