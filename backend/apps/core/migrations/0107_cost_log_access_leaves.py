"""The 'all' access sets of the five models that hold a cost log learn its leaf (Q664, Q666:
"there should be a cost.log anomolies"; "a running log the users clear"). A role granted '@all'
reads the stored set ("a leaf added later is in no list until someone adds it", Bill, 2026-09-20),
so without this no one could read the log, filter a list by it or clear it. The narrowed copies of
'all' (all_less_<kinds>, core 0105) get it unless cost is what they lack. A set the company named
itself (all_less_private) is the company's: it is left alone and printed (Q706, Bill: "yes"), told
apart by access.rules_own_set, as in 0105. Roles that name their leaves are given nothing.
Frozen: the leaves are literals here.
"""
from django.db import migrations

NEW_LEAVES = {'item': 'cost.log', 'inventory_layer': 'cost.log', 'workorder': 'cost.log',
              'bill_of_material': 'config.cost_log', 'serial': 'config.cost_log'}
DERIVED = 'all_less_'


def grown(config, leaf):
    """The definition's config with the leaf in its 'all' set and in each copy the rule narrowed that
    keeps cost; unchanged when it has no 'all' set."""
    from apps.core.services.access import rules_own_set
    config = dict(config or {})
    access = config.get('access')
    if not isinstance(access, dict) or not isinstance(access.get('sets'), dict) \
            or not isinstance(access['sets'].get('all'), list):
        return config
    sets = dict(access['sets'])
    for name, members in access['sets'].items():
        keeps_cost = name == 'all' or (
            rules_own_set(name) == 'all' and 'cost' not in name[len(DERIVED):].split('_'))
        if keeps_cost and isinstance(members, list) and leaf not in members:
            sets[name] = sorted([*members, leaf])
    config['access'] = {**access, 'sets': sets}
    return config


def say_left_alone(migration, model, config, leaf):
    """Print each all_less_ set the company named itself: it is not given the leaf."""
    from apps.core.services.access import rules_own_set
    for name, members in sorted(config['access']['sets'].items()):
        if name.startswith(DERIVED) and not rules_own_set(name) and leaf not in (members or []):
            print(f'  {migration} {model}: set {name} left as the company wrote it, without {leaf}')


def forward(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for model, leaf in NEW_LEAVES.items():
        for s in Setting.objects.filter(purpose='wc:model', parent_model__iexact=model):
            if not isinstance(s.config, dict):
                continue
            config = grown(s.config, leaf)
            if config != s.config:
                say_left_alone('core.0107', model, config, leaf)
                Setting.objects.filter(pk=s.pk).update(config=config)
    from apps.core.services.access import clear_cache
    clear_cache()


class Migration(migrations.Migration):
    dependencies = [('core', '0106_employees_view_a_messages_purpose')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
