"""An installed company may put a receipt on hold from its screen (browser walk 2026-12-30, defect 30).

on-hold holds every kind that posts (Bill, Q873), and posting has refused a receipt at on-hold since; the receipt's
status list did not have the word, so no screen could set it. As 0093 did for released and signoff-request: the
receipt's definition (Setting wc:model) gets the value at the end of its status lists (selectlists.status and
behaviors.status.options) when they do not have it. Everything the company has stays: its values, order and labels. A
missing or empty list, which takes any status, is left. No document changes. A second run adds nothing.

Backwards nothing goes: a receipt may hold it.
"""
from django.db import migrations

ADDED = {'receipt': ('on-hold',)}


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
        print(f'\n  on-hold on a receipt: {seen} status list(s) read, {added} value(s) added')


class Migration(migrations.Migration):

    dependencies = [('transactions', '0096_adjustment_is_a_workorder_line_behavior')]

    operations = [migrations.RunPython(add, migrations.RunPython.noop)]
