"""The 'all' access set of a Connection learns the leaves a carrier's settings gained: what the
company charges for its own delivery (config.local_delivery) and the USPS price type. "A leaf added
later is in no list until someone adds it" (Bill, 2026-09-20), so an admin could not have set them.
Frozen: the leaves are literals here. A set the company named itself is left alone and printed (Q706).
"""
import importlib

from django.db import migrations

NEW_LEAVES = ('config.local_delivery.base_charge', 'config.local_delivery.charge_per_lb',
              'config.local_delivery.zip_codes', 'config.settings.price_type')


def forward(apps, schema_editor):
    growing = importlib.import_module('apps.core.migrations.0107_cost_log_access_leaves')
    Setting = apps.get_model('core', 'Setting')
    for s in Setting.objects.filter(purpose='wc:model', parent_model__iexact='connection'):
        if not isinstance(s.config, dict):
            continue
        config = s.config
        for leaf in NEW_LEAVES:
            grown = growing.grown(config, leaf)
            if grown != config:
                growing.say_left_alone('sync.0016', 'connection', grown, leaf)
            config = grown
        if config != s.config:
            Setting.objects.filter(pk=s.pk).update(config=config)
    from apps.core.services.access import clear_cache
    clear_cache()


class Migration(migrations.Migration):
    dependencies = [('sync', '0015_bundle_connection_may_be_empty'), ('core', '0112_rep_reads_named_settings')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
