"""An installed workorder line's definition says what its adjustment field is (2026-12-29).

transactions 0094 gave a workorder line the JSON field ``adjustment``; the code computes its behavior
(field_behaviors: json, labelled by its leaf name), but the stored definitions, which the forms read, never gained it:
the three shipped packages lacked it (test_refresh_model_behaviors failed on them) and so does a database installed
from them. The packages gain it in the same commit; this carries it to a database that is running.

Additive, as refresh_model_behaviors is: the entry is added only where the definition (Setting wc:model,
workorder_line) has a behaviors object without one. An entry a company has under that name stays as it is. A
definition with no behaviors object is left. A second run adds nothing. Frozen: the value is a literal here, as the
packages ship it.

Backwards nothing goes (the reverse is a no-op): the entry describes a field that stays.
"""
from django.db import migrations

BEHAVIOR = {'type': 'json', 'label': 'adjustment'}


def add(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    added = 0
    for setting in Setting.objects.filter(purpose='wc:model', parent_model='workorder_line').order_by('pk'):
        config = setting.config if isinstance(setting.config, dict) else {}
        behaviors = config.get('behaviors')
        if not isinstance(behaviors, dict) or 'adjustment' in behaviors:
            continue
        behaviors['adjustment'] = dict(BEHAVIOR)
        Setting.objects.filter(pk=setting.pk).update(config=config)
        added += 1
    if added:
        print(f'\n  workorder_line: the adjustment behavior added to {added} definition(s)')


class Migration(migrations.Migration):

    dependencies = [('transactions', '0095_canceled_is_listed')]

    operations = [migrations.RunPython(add, migrations.RunPython.noop)]
