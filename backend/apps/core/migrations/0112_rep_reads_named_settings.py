"""A rep reads the Settings their screens fetch, by name, and no other (review of 2026-12-26, 4).

Settings are open to the company's own people and Alice. A rep's login now goes by the rep block on the
Setting definition: no block, or one with no scope, is no row. This gives a stored definition that has
none the block that ships. A block with a scope of its own is the company's: it is left alone, and printed.
Frozen: the block is a literal here.
"""
from django.db import migrations

BLOCK = {
    'view': ['@all'], 'edit': [],
    'scope': {'purpose__in': ['wc:model', 'wc:company_profile', 'wc:ui', 'wc:dd_card', 'wc:system', 'wc:page_help',
                              'wc:db_defaults', 'wc:model_related', 'wc:workbench_fields']},
    'edit_scope': {}, 'create': False, 'delete': False}


def with_the_block(config):
    """A Setting definition's config with the rep's block; unchanged when it has no roles, or its own block."""
    access = config.get('access')
    roles = access.get('roles') if isinstance(access, dict) else None
    if not isinstance(roles, dict):
        return config
    held = roles.get('rep')
    if isinstance(held, dict) and 'scope' in held:
        return config
    return {**config, 'access': {**access, 'roles': {**roles, 'rep': BLOCK}}}


def forward(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for s in Setting.objects.filter(purpose='wc:model', parent_model__iexact='setting'):
        if not isinstance(s.config, dict):
            continue
        config = with_the_block(s.config)
        if config != s.config:
            print('  core.0112 setting: a rep reads the Settings their screens fetch, by purpose')
            Setting.objects.filter(pk=s.pk).update(config=config)
        elif (((s.config.get('access') or {}).get('roles') or {}).get('rep') or BLOCK).get('scope') != BLOCK['scope']:
            print(f"  core.0112 setting: the company's own rep block is left alone (Setting {s.pk})")
    from apps.core.services.access import clear_cache
    clear_cache()


class Migration(migrations.Migration):
    dependencies = [('core', '0111_installed_rows_can_be_read')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
