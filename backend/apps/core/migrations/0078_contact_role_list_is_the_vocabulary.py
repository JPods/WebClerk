from django.db import migrations


# The contact definition's role select list still offered 'employee', 'manager', 'viewer' and
# 'superuser' and did not offer 'support' (0076 renamed the role and the model's choices, not
# this list), so a contact could not be saved with the support role (2026-11-28). The list is
# access.LOGIN_ROLES, each labelled with its own name.

ROLES = ('admin', 'accounting', 'sales', 'production', 'warehouse', 'support', 'agent', 'rep',
         'customer', 'buyer', 'vendor', 'manufacturer', 'user')


def role_list():
    return [{'label': r, 'value': r} for r in ROLES]


def forward(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for setting in Setting.objects.filter(purpose='wc:model', parent_model='contact'):
        config = dict(setting.config or {})
        lists = dict(config.get('selectlists') or {})
        if lists.get('role') == role_list():
            continue
        lists['role'] = role_list()
        config['selectlists'] = lists
        Setting.objects.filter(pk=setting.pk).update(config=config)


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0077_contact_action_links'),
    ]

    operations = [
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
