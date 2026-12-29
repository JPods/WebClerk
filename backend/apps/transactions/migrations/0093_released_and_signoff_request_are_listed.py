"""An installed company may set the statuses the posting messages name (Bill, Q832): 'released' on a workorder, and
'signoff-request', which holds a document out of the GL until it is signed off, on an invoice, a cash record, a receipt
and a workorder.

As 0092 did for no-journal: each model's definition (Setting wc:model) gets the value at the end of its status lists
(selectlists.status and behaviors.status.options) when they do not have it. Everything the company has stays: its
values, order and labels. A missing or empty list, which takes any status, is left. No document changes. A second run
adds nothing.

Backwards nothing goes: a document may hold one.
"""
from django.db import migrations

ADDED = {'invoice': ('signoff-request',), 'cash': ('signoff-request',), 'receipt': ('signoff-request',),
         'workorder': ('released', 'signoff-request')}


def _value(option):
    return option.get('value') if isinstance(option, dict) else option


def add(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    seen = added = 0
    for setting in Setting.objects.filter(purpose='wc:model', parent_model__in=ADDED).order_by('pk'):
        config = setting.config if isinstance(setting.config, dict) else {}
        behavior = (config.get('behaviors') or {}).get('status')
        changed = False
        for holder, key in ((config.get('selectlists'), 'status'), (behavior, 'options')):
            have = holder.get(key) if isinstance(holder, dict) else None
            if not isinstance(have, list) or not have:
                continue
            seen += 1
            for value in ADDED[setting.parent_model]:
                if value not in map(_value, have):
                    have.append({'label': value, 'value': value} if isinstance(have[0], dict) else value)
                    added, changed = added + 1, True
        if changed:
            Setting.objects.filter(pk=setting.pk).update(config=config)
    if seen:
        print(f'\n  released, signoff-request: {seen} status list(s) read, {added} value(s) added')


class Migration(migrations.Migration):

    dependencies = [('transactions', '0092_no_journal_is_a_status'),
                    ('core', '0101_profile_drops_auto_send')]

    operations = [migrations.RunPython(add, migrations.RunPython.noop)]
