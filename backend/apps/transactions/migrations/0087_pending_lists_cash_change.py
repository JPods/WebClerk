"""The pending definition's purpose list gains cash-change: a payment recorded, corrected or deleted writes one
(Bill, Q557). core 0041 wrote the list from pending.PURPOSES."""
from django.db import migrations

PURPOSE, LABEL = 'cash-change', 'Cash — a payment recorded, corrected or deleted'


def forward(apps, schema_editor):
    Setting, changed = apps.get_model('core', 'Setting'), 0
    for row in Setting.objects.filter(purpose='wc:model', parent_model='pending'):
        options = ((row.config or {}).get('selectlists') or {}).get('purpose')
        if not isinstance(options, list) or any((o.get('value') if isinstance(o, dict) else o) == PURPOSE for o in options):
            continue
        lists = {**row.config['selectlists'], 'purpose': [*options, {'label': LABEL, 'value': PURPOSE}]}
        Setting.objects.filter(pk=row.pk).update(config={**row.config, 'selectlists': lists})
        changed += 1
    print(f'\n  pending purposes: {changed} settings gain {PURPOSE}')


class Migration(migrations.Migration):

    dependencies = [('transactions', '0086_cash_amounts_are_positive')]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
