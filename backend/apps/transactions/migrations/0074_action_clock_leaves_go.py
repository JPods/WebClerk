from django.db import migrations

# The clock writes time entries (revision 6): action.config.times is no longer a field, so its
# leaves leave the action definition's stored access, every set and every role's lists. The data
# itself is emptied by manage.py drop_time_history (Q480), which must follow migrate at deploy.

PREFIX = 'config.times'


def gone(path) -> bool:
    return isinstance(path, str) and (path == PREFIX or path.startswith(PREFIX + '.'))


def ruled(config):
    config = dict(config or {})
    access = dict(config.get('access') or {})
    access['sets'] = {name: ([p for p in members if not gone(p)] if isinstance(members, list) else members)
                      for name, members in (access.get('sets') or {}).items()}
    access['roles'] = {role: ({k: ([p for p in v if not gone(p)] if k in ('view', 'edit') and isinstance(v, list) else v)
                               for k, v in block.items()} if isinstance(block, dict) else block)
                       for role, block in (access.get('roles') or {}).items()}
    config['access'] = access
    return config


def forward(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for setting in Setting.objects.filter(purpose='wc:model', parent_model='action'):
        if not (setting.config or {}).get('access'):
            continue
        config = ruled(setting.config)
        if config != setting.config:
            Setting.objects.filter(pk=setting.pk).update(config=config)


class Migration(migrations.Migration):

    dependencies = [
        ('transactions', '0073_time_roles_and_statuses'),
    ]

    operations = [
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
