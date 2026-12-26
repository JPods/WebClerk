"""The 'all' access sets of the documents learn the leaves a packed box now has (order~pack,
Bill, 2026-12-26, Q611): its number, its pallet, when it was packed, what its goods weigh, whether
it was weighed and confirmed, and the order line its goods are of. A stored set learns no leaf by
itself ("a leaf added later is in no list until someone adds it", Bill, 2026-09-20), so without
this order~packing shows no role its boxes. The narrowed copies of 'all' get them too (none is a
cost). Roles that name their leaves are given nothing. Frozen: the leaves are literals here. Core 0107's
growing function is not used: it leaves a cost out of the narrowed copies, and these are none.
"""
from django.db import migrations

MODELS = ('order', 'invoice', 'quote', 'purchase', 'receipt', 'workorder')
KNOWN = 'shipping.packages.weight'          # a set that reads boxes at all
NEW_LEAVES = tuple(f'shipping.packages.{leaf}' for leaf in (
    'id', 'parent_id', 'dt_packed', 'goods_weight', 'weighed', 'weight_confirmed', 'items.line_id'))


def grown(sets):
    """The access sets with a box's new leaves in 'all' and in each narrowed copy that reads boxes."""
    return {name: sorted({*members, *NEW_LEAVES})
            if (name == 'all' or name.startswith('all_less_')) and isinstance(members, list) and KNOWN in members
            else members for name, members in sets.items()}


def forward(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for model in MODELS:
        for s in Setting.objects.filter(purpose='wc:model', parent_model__iexact=model):
            access = s.config.get('access') if isinstance(s.config, dict) else None
            if not isinstance(access, dict) or not isinstance(access.get('sets'), dict):
                continue
            sets = grown(access['sets'])
            if sets != access['sets']:
                print(f'  core.0111 {model}: the leaves of a packed box added to the stored sets')
                Setting.objects.filter(pk=s.pk).update(config={**s.config, 'access': {**access, 'sets': sets}})
    from apps.core.services.access import clear_cache
    clear_cache()


class Migration(migrations.Migration):
    dependencies = [('core', '0110_order_cancel_leaf')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
