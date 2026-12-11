from django.db import migrations


# Bill, 2026-12-11: "In action, project_name does not query to offer existing projects". The
# action form showed project_name, a text field. It shows project_id, which searches projects and
# offers to add one; the save copies the project's name and ida onto the action
# (ActionBehaviour.before_save). Only the form entry that is still project_name is changed; a
# form that already shows project_id is left as it is.
def forward(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for setting in Setting.objects.filter(purpose='wc:model', parent_model='action'):
        config = setting.config or {}
        forms = ((config.get('layout') or {}).get('form') or {})
        changed = False
        for form in forms.values() if isinstance(forms, dict) else ():
            for section in (form.get('sections') or []) if isinstance(form, dict) else ():
                for column in section.get('columns') or []:
                    fields = column.get('fields') or []
                    if any(isinstance(f, dict) and f.get('field') == 'project_id' for f in fields):
                        continue
                    for i, f in enumerate(fields):
                        if isinstance(f, dict) and f.get('field') == 'project_name':
                            fields[i] = {'field': 'project_id', 'label': 'project'}
                            changed = True
        if changed:
            Setting.objects.filter(pk=setting.pk).update(config=config)


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0090_phone_lists'),
    ]

    operations = [
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
