"""The 'all' access sets of the documents learn the leaves a packed box now has (order~pack,
Bill, 2026-12-26, Q611): its number, its pallet, when it was packed, what its goods weigh, whether
it was weighed and confirmed, and the order line its goods are of. A stored set learns no leaf by
itself ("a leaf added later is in no list until someone adds it", Bill, 2026-09-20), so without
this order~packing shows no role its boxes. The copies of 'all' the rule narrowed get them too: none
is a cost. A set the company named itself is left alone and printed (Q706, Bill: "yes"), told apart by
access.rules_own_set, as in 0107. Roles that name their leaves are given nothing.
Frozen: the leaves are literals here.
"""
from django.db import migrations

MODELS = ('order', 'invoice', 'quote', 'purchase', 'receipt', 'workorder')
KNOWN = 'shipping.packages.weight'          # a set that reads boxes at all
NEW_LEAVES = tuple(f'shipping.packages.{leaf}' for leaf in (
    'id', 'parent_id', 'dt_packed', 'goods_weight', 'weighed', 'weight_confirmed', 'items.line_id'))


def reads_boxes(members):
    return isinstance(members, list) and KNOWN in members


def grown(sets):
    """The access sets with a box's new leaves in 'all' and in each copy the rule narrowed from it."""
    from apps.core.services.access import rules_own_set
    return {name: sorted({*members, *NEW_LEAVES})
            if reads_boxes(members) and (name == 'all' or rules_own_set(name) == 'all') else members
            for name, members in sets.items()}


def forward(apps, schema_editor):
    from apps.core.services.access import clear_cache, rules_own_set
    Setting = apps.get_model('core', 'Setting')
    for model in MODELS:
        for s in Setting.objects.filter(purpose='wc:model', parent_model__iexact=model):
            access = s.config.get('access') if isinstance(s.config, dict) else None
            if not isinstance(access, dict) or not isinstance(access.get('sets'), dict):
                continue
            sets = grown(access['sets'])
            if sets == access['sets']:
                continue
            print(f'  core.0113 {model}: the leaves of a packed box added to the stored sets')
            for name, members in sets.items():
                if name.startswith('all_less_') and rules_own_set(name) is None and reads_boxes(members):
                    print(f'  core.0113 {model}: set {name} left as the company wrote it, without the leaves of a packed box')
            Setting.objects.filter(pk=s.pk).update(config={**s.config, 'access': {**access, 'sets': sets}})
    clear_cache()


class Migration(migrations.Migration):
    dependencies = [('core', '0112_rep_reads_named_settings')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
