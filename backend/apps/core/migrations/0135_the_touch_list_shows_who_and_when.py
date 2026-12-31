"""The touch list shows who a touch was with and when (browser pass m29, 2026-12-31, defect 39).

The shipped list of touches had the columns ida, purpose, name, status, contact, type and comments.process. A
touch has no name, contact or type, so a row read "58 New": no contact, no subject and no date, and a person who
had logged a call could not find it again except by its number. The list is now ida, attention (the contact's
name, copied on the touch), channel, direction, subject, purpose, dt_created and status: ida first, then who,
what, why and when. layouts.json and the three shipped packages carry it in the same commit; this carries it to a
database that is running.

Only a list that is still the one shipped is replaced. A list a company changed (other columns, another order,
its own widths, a column hidden) is its own: it is left as it is and printed. A definition with no default list
is left. A second run changes nothing. Frozen: the columns are literals here, as the packages ship them.

Backwards nothing goes (the reverse is a no-op): the columns name fields that stay.
"""
from django.db import migrations


def _columns(spec):
    return [{'field': field, 'label': field.split('.')[-1] if '.' not in field else '.' + field.split('.')[-1],
             'width': width, 'visible': True} for field, width in spec]


SHIPPED_BEFORE = _columns([('ida', 100), ('purpose', 140), ('name', 140), ('status', 80), ('contact', 140),
                           ('type', 80), ('comments.process', 200)])
SHIPPED_NOW = _columns([('ida', 100), ('attention', 140), ('channel', 80), ('direction', 80), ('subject', 200),
                        ('purpose', 120), ('dt_created', 100), ('status', 80)])


def show_who_and_when(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for setting in Setting.objects.filter(purpose='wc:model', parent_model='touch').order_by('pk'):
        config = setting.config if isinstance(setting.config, dict) else {}
        layout = config.get('layout')
        lists = layout.get('list') if isinstance(layout, dict) else None
        default = lists.get('default') if isinstance(lists, dict) else None
        columns = default.get('columns') if isinstance(default, dict) else None
        if not isinstance(columns, list) or columns == SHIPPED_NOW:
            continue
        if columns != SHIPPED_BEFORE:
            named = [c.get('field') if isinstance(c, dict) else c for c in columns]
            print(f"\n  touch (definition {setting.pk}): its list is the company's own, left as it is: {named}")
            continue
        default['columns'] = [dict(column) for column in SHIPPED_NOW]
        Setting.objects.filter(pk=setting.pk).update(config=config)
        print(f'\n  touch (definition {setting.pk}): the list now shows attention, channel, direction, subject, '
              f'purpose, dt_created and status after ida')


class Migration(migrations.Migration):

    dependencies = [('core', '0134_a_project_is_looked_up_by_its_name')]

    operations = [migrations.RunPython(show_who_and_when, migrations.RunPython.noop)]
