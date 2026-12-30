"""The 'all' access set of a Report learns the two keys of config.params_from_record that the shipped reports use:
contact_id (Export vCard, reports 460 and 461) and ids (the Email reports and the Inventory Adjustment List).

params_from_record says which of a record's fields a report's action is sent from that record's page. It is a map with
open keys, whose keys are leaves of no role until they are named (field_leaves.OPEN_MAP_KEYS), so GET /wcapi/report/
handed it to nobody and Export vCard answered "contact_id required". The keys are named now; a role granted '@all'
reads the stored set ("a leaf added later is in no list until someone adds it", Bill, 2026-09-20), so the stored set
is given them here, by core 0107's function: 'all' and the copies of it the rule narrowed. A set the company named
itself is left alone and printed (Q706); roles that name their leaves are given nothing. Only adds; a second run finds
the leaves there and changes nothing; the reverse does nothing. Frozen: the leaves are literals here.
"""
import importlib

from django.db import migrations

NEW_LEAVES = ('config.params_from_record.contact_id', 'config.params_from_record.ids')


def forward(apps, schema_editor):
    growing = importlib.import_module('apps.core.migrations.0107_cost_log_access_leaves')
    Setting = apps.get_model('core', 'Setting')
    for s in Setting.objects.filter(purpose='wc:model', parent_model__iexact='report'):
        if not isinstance(s.config, dict):
            continue
        config = s.config
        for leaf in NEW_LEAVES:
            config = growing.grown(config, leaf)
        if config != s.config:
            print(f'  core.0132 report: {", ".join(NEW_LEAVES)} added to the stored sets')
            for leaf in NEW_LEAVES:
                growing.say_left_alone('core.0132', 'report', config, leaf)
            Setting.objects.filter(pk=s.pk).update(config=config)
    from apps.core.services.access import clear_cache
    clear_cache()


class Migration(migrations.Migration):
    dependencies = [('core', '0131_inventory_adjustment_in_a_saved_side_menu')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
