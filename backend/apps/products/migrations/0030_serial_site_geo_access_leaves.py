"""The serial definition's 'all' access set learns site.geo.* and site.structure_uuid (Bill, 2026-12-11:
where a unit is installed, or was last inspected). A role granted '@all' reads this stored set ("a leaf
added later is in no list until someone adds it", Bill, 2026-09-20), so without this the door would
ignore a position on save and project it out on read. The portal roles name their leaves and are not
given these. Frozen: the leaves are literals here.
"""
from django.db import migrations

NEW_LEAVES = ('site.geo.accuracy', 'site.geo.altitude', 'site.geo.dt', 'site.geo.lat', 'site.geo.lng',
              'site.structure_uuid')


def grown(config):
    """The definition's config with its 'all' set grown; unchanged when it has no sets."""
    config = dict(config or {})
    access = config.get('access')
    if not isinstance(access, dict) or not isinstance(access.get('sets'), dict) \
            or not isinstance(access['sets'].get('all'), list):
        return config
    sets = dict(access['sets'])
    current = list(sets['all'])
    for leaf in NEW_LEAVES:
        if leaf not in current:
            current.append(leaf)
    sets['all'] = sorted(current)
    config['access'] = {**access, 'sets': sets}
    return config


def forward(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for s in Setting.objects.filter(purpose='wc:model', parent_model__iexact='serial'):
        if not isinstance(s.config, dict):
            continue
        config = grown(s.config)
        if config != s.config:
            Setting.objects.filter(pk=s.pk).update(config=config)
    from apps.core.services.access import clear_cache
    clear_cache('serial')


class Migration(migrations.Migration):
    dependencies = [('products', '0029_bom_item_copies')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
