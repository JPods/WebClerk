from django.db import migrations


# Staff could not read what their work rests on (Bill, 2026-11-28, after logging in as each role):
#   accounting  could not read the journal, purchases, receipts, items or contacts;
#   production and warehouse got their own contact back as a row with no fields;
#   only admin could read projects, though every staff role reads and changes their actions.
# Each role below reads every leaf of the model and changes none. A role that already has a block
# keeps it.

READ = {
    'gl_journal': ('accounting',),
    'purchase': ('accounting',),
    'receipt': ('accounting',),
    'item': ('accounting',),
    'contact': ('accounting', 'production', 'warehouse'),
    'project': ('accounting', 'sales', 'production', 'warehouse', 'support'),
}


def read_only():
    return {'view': ['@all'], 'edit': [], 'scope': {}, 'create': False, 'delete': False,
            'edit_scope': {}}


def with_readers(config, roles):
    config = dict(config or {})
    access = dict(config.get('access') or {})
    blocks = dict(access.get('roles') or {})
    for role in roles:
        blocks.setdefault(role, read_only())
    access['roles'] = blocks
    config['access'] = access
    return config


def forward(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for setting in Setting.objects.filter(purpose='wc:model', parent_model__in=list(READ)):
        config = with_readers(setting.config, READ[setting.parent_model])
        if config != setting.config:
            Setting.objects.filter(pk=setting.pk).update(config=config)


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0078_contact_role_list_is_the_vocabulary'),
    ]

    operations = [
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
