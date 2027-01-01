"""A project's priority list ends at 5 on a database that is running (Bill, 2027-01-01, Q920: "drop 6").

The shipped project list offered "6 - Lowest", and the database takes 1 to 5 (transactions/models/project.py), so
choosing it was refused. The three shipped packages no longer offer it; this takes it off an installed definition.

Only that one entry goes: value 6, still labelled as it shipped. Every other entry keeps its place, its label and
whatever else it says. A 6 a company gave another label is its own: it stays and is printed. The Action's list,
where 6 is a priority, is not read. A second run changes nothing. Frozen: the entry is a literal here.

Backwards nothing goes (the reverse is a no-op): the entry names a value no project can hold.
"""
from django.db import migrations

VALUE, LABEL = '6', '6 - Lowest'


def _is_six(option):
    return isinstance(option, dict) and str(option.get('value')) == VALUE


def drop_six(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for setting in Setting.objects.filter(purpose='wc:model', parent_model='project').order_by('pk'):
        config = setting.config if isinstance(setting.config, dict) else {}
        lists = config.get('selectlists')
        options = lists.get('priority') if isinstance(lists, dict) else None
        if not isinstance(options, list):
            continue
        for option in options:
            if _is_six(option) and option.get('label') != LABEL:
                print(f'\n  project (definition {setting.pk}): its priority 6 is the company\'s own, left as it is: '
                      f'{option}. A project takes 1 to 5')
        kept = [option for option in options if not (_is_six(option) and option.get('label') == LABEL)]
        if len(kept) == len(options):
            continue
        lists['priority'] = kept
        Setting.objects.filter(pk=setting.pk).update(config=config)
        print(f'\n  project (definition {setting.pk}): "{LABEL}" is off its priority list')


class Migration(migrations.Migration):

    dependencies = [('core', '0135_the_touch_list_shows_who_and_when')]

    operations = [migrations.RunPython(drop_six, migrations.RunPython.noop)]
