from django.db import migrations


# One name for the status (Bill, 2026-12-01: "I think we should have one or the other. I prefer
# on-hold (on_hold looks like a variable)"). The stored value stays on_hold; what a person reads
# is "On-hold", on every model's status list.

def forward(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for setting in Setting.objects.filter(purpose='wc:model'):
        config = dict(setting.config or {})
        lists = dict(config.get('selectlists') or {})
        changed = False
        for field, options in lists.items():
            if not isinstance(options, list):
                continue
            for option in options:
                if isinstance(option, dict) and option.get('value') == 'on_hold' and option.get('label') != 'On-hold':
                    option['label'] = 'On-hold'
                    changed = True
        if changed:
            config['selectlists'] = lists
            Setting.objects.filter(pk=setting.pk).update(config=config)


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0086_contact_role_assignee'),
    ]

    operations = [
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
