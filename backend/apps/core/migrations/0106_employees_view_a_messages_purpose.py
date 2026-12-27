"""Employees view `purpose` on their own messages to Alice (S2-003, w3 review change 3).

The shipped ai_message list shows the column, and a filter typed under it was refused for every
employee but an admin, whose list did not name the leaf. Added where a role's list names its
leaves and lacks it; a role on a set, or with no block, is left.
"""
from django.db import migrations

ROLES = ('accounting', 'sales', 'production', 'warehouse', 'support')


def forward(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for setting in Setting.objects.filter(purpose='wc:model', parent_model='ai_message'):
        config = setting.config if isinstance(setting.config, dict) else {}
        roles = (config.get('access') or {}).get('roles') or {}
        changed = False
        for role in ROLES:
            block = roles.get(role)
            view = block.get('view') if isinstance(block, dict) else None
            if (isinstance(view, list) and view and 'purpose' not in view
                    and not any(str(p).startswith('@') for p in view)):
                view.append('purpose')
                changed = True
        if changed:
            Setting.objects.filter(pk=setting.pk).update(config=config)


class Migration(migrations.Migration):

    dependencies = [('core', '0105_company_figures_stay_inside')]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
