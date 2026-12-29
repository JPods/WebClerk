"""An installed company may set the status no-journal, which holds a document out of the GL (Bill, Q823).

The save door refuses a status that is not on the model's list, and an upgrade does not load the shipped
definitions again. So every invoice, cash, receipt and workorder definition (Setting wc:model) gets the value at the
end of its status lists (selectlists.status and behaviors.status.options) when they do not have it. Everything the company has stays: its values, order and
labels. A missing or empty list, which takes any status, is left. No document changes. A second run adds nothing.

Backwards nothing goes: a document may hold it.
"""
from django.db import migrations

VALUE = 'no-journal'
MODELS = ('invoice', 'cash', 'receipt', 'workorder')


def _value(option):
    return option.get('value') if isinstance(option, dict) else option


def add(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    seen = added = 0
    for setting in Setting.objects.filter(purpose='wc:model', parent_model__in=MODELS).order_by('pk'):
        config = setting.config if isinstance(setting.config, dict) else {}
        behavior = (config.get('behaviors') or {}).get('status')
        changed = False
        for holder, key in ((config.get('selectlists'), 'status'), (behavior, 'options')):
            have = holder.get(key) if isinstance(holder, dict) else None
            if not isinstance(have, list) or not have:
                continue
            seen += 1
            if VALUE not in map(_value, have):
                have.append({'label': VALUE, 'value': VALUE} if isinstance(have[0], dict) else VALUE)
                added, changed = added + 1, True
        if changed:
            Setting.objects.filter(pk=setting.pk).update(config=config)
    if seen:
        print(f'\n  no-journal: {seen} status list(s) read, added to {added}')


class Migration(migrations.Migration):

    dependencies = [('transactions', '0091_production_and_warehouse_read_cash'),
                    ('core', '0101_profile_drops_auto_send')]

    operations = [migrations.RunPython(add, migrations.RunPython.noop)]
