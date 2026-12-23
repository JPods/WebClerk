from django.db import migrations

# A time entry's status list learns 'applied' (Bill, 2026-12-23: My Week's Apply puts approved hours on
# their order and locks them; Q532-Q534). Placed after 'open'. Frozen: literals here.

APPLIED = {'label': 'Applied — on its order, changed there', 'value': 'applied'}


def forward(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for setting in Setting.objects.filter(purpose='wc:model', parent_model='time_entry'):
        config = dict(setting.config or {})
        lists = config.get('selectlists')
        if not isinstance(lists, dict) or not isinstance(lists.get('status'), list):
            continue
        options = lists['status']
        value = lambda o: o.get('value') if isinstance(o, dict) else o      # noqa: E731
        if 'applied' in [value(o) for o in options]:
            continue
        at = next((i + 1 for i, o in enumerate(options) if value(o) == 'open'), len(options))
        new = APPLIED if not options or isinstance(options[0], dict) else 'applied'
        config['selectlists'] = {**lists, 'status': [*options[:at], new, *options[at:]]}
        Setting.objects.filter(pk=setting.pk).update(config=config)


class Migration(migrations.Migration):

    dependencies = [
        ('transactions', '0076_time_entry_dt_applied'),
    ]

    operations = [
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
