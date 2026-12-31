"""A project found from another record's project box is named by its name (browser walk 2026-12-31, defect 35).

The project_id of an Action, a touch and a time entry is a lookup on project, and its stored behavior named no
display field. The lookup then shows the first of display_name, attention, name that the found record has, and a
project's attention is its priority: every match in an Action's project box read "normal", so nobody could tell
the projects apart. The code now computes ``display: name`` for it (field_behaviors._POINTER_DISPLAY) and the three
shipped packages carry it in the same commit; this carries it to a database that is running.

Additive, as refresh_model_behaviors is: only an entry that is still the one shipped (a lookup on project with no
display and no key but its label) takes the display. An entry a company changed (another model, its own display,
any other key) is its own and is left as it is and printed. A second run changes nothing. Frozen: the values are
literals here, as the packages ship them.

Backwards nothing goes (the reverse is a no-op): the entry describes a field that stays.
"""
from django.db import migrations

MODELS = ('action', 'touch', 'time_entry')
FIELD = 'project_id'
SHIPPED_BEFORE = {'type': 'lookup', 'model': 'project'}
DISPLAY = 'name'


def name_it(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for setting in Setting.objects.filter(purpose='wc:model', parent_model__in=MODELS).order_by('pk'):
        config = setting.config if isinstance(setting.config, dict) else {}
        behaviors = config.get('behaviors')
        entry = behaviors.get(FIELD) if isinstance(behaviors, dict) else None
        if not isinstance(entry, dict) or entry.get('display') == DISPLAY:
            continue
        if {k: v for k, v in entry.items() if k != 'label'} != SHIPPED_BEFORE:
            print(f'\n  {setting.parent_model}: its {FIELD} behavior is the company\'s own, left as it is: {entry}')
            continue
        entry['display'] = DISPLAY
        Setting.objects.filter(pk=setting.pk).update(config=config)
        print(f'\n  {setting.parent_model}: {FIELD} now shows the project\'s name')


class Migration(migrations.Migration):

    dependencies = [('core', '0133_collaborators_see_the_projects_and_actions_that_list_them')]

    operations = [migrations.RunPython(name_it, migrations.RunPython.noop)]
