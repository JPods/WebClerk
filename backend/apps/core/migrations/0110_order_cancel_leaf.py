"""The 'all' access set of an order learns lines.quantity.cancel, and an order line's learns
quantity.cancel. order~complete cuts each open line to what was invoiced and keeps the rest as
quantity.cancel (Bill, 2026-11-30), through the save door as a person's own edit; the leaf was
declared in the schema after the stored sets were written ("a leaf added later is in no list
until someone adds it", Bill, 2026-09-20), so the command answered 403 on an order with open
lines for every role, admin included. The narrowed copies of 'all' that keep cost get it too, and so
does the order set the shipped rep edits through, all_less_cost_margin (Q705, Bill: "yes reps may
complete an order entry"): the leaf is no cost, but core 0107's function, which does the growing,
passes over every set that lacks cost, so that cost.log never reaches a rep. No other set that lacks
cost gets it, and roles that name their leaves are given nothing. Frozen: the leaves are literals here.
So a set the company named itself is left alone here too, and printed (Q706).
"""
import importlib

from django.db import migrations

NEW_LEAVES = {'order': 'lines.quantity.cancel', 'order_line': 'quantity.cancel'}
#: The set the shipped rep views and edits orders through (core 0105 made it from 'all').
REP_SET = 'all_less_cost_margin'


def for_the_rep(config, leaf):
    """An order definition's config with the leaf in the shipped rep's set; unchanged when it has none."""
    access = config.get('access')
    sets = access.get('sets') if isinstance(access, dict) else None
    members = sets.get(REP_SET) if isinstance(sets, dict) else None
    if not isinstance(members, list) or leaf in members:
        return config
    return {**config, 'access': {**access, 'sets': {**sets, REP_SET: sorted([*members, leaf])}}}


def forward(apps, schema_editor):
    growing = importlib.import_module('apps.core.migrations.0107_cost_log_access_leaves')
    Setting = apps.get_model('core', 'Setting')
    for model, leaf in NEW_LEAVES.items():
        for s in Setting.objects.filter(purpose='wc:model', parent_model__iexact=model):
            if not isinstance(s.config, dict):
                continue
            grown = growing.grown(s.config, leaf)
            config = for_the_rep(grown, leaf) if model == 'order' else grown
            if config != s.config:
                print(f'  core.0110 {model}: {leaf} added to the stored sets')
                if config != grown:
                    print(f'  core.0110 {model}: a rep may complete an order with open lines, {REP_SET} has {leaf}')
                growing.say_left_alone('core.0110', model, config, leaf)
                Setting.objects.filter(pk=s.pk).update(config=config)
    from apps.core.services.access import clear_cache
    clear_cache()


class Migration(migrations.Migration):
    dependencies = [('core', '0109_rep_creates_no_invoice')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
