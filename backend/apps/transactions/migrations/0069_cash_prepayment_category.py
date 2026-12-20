"""Cash paid to a vendor before the bill is marked by its category, ``prepayment`` (Bill, 2026-12-20,
Q417): the cash definition's category list offers it. No column changes.

It is written here and not in core because it is cash's value; a list that already offers it is left.
"""
from django.db import migrations

OPTION = {'label': 'Prepayment', 'value': 'prepayment'}


def _value(option):
    return option.get('value') if isinstance(option, dict) else option


def forward(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for setting in Setting.objects.filter(purpose='wc:model', parent_model='cash'):
        lists = (setting.config or {}).get('selectlists') or {}
        offered = lists.get('category') or []
        if not isinstance(offered, list) or not offered or OPTION['value'] in map(_value, offered):
            continue                                # 0070 fills an empty list and the older {gl_map: ..}
        at = [_value(o) for o in offered].index('deposit') + 1 if 'deposit' in map(_value, offered) else len(offered)
        config = {**setting.config, 'selectlists': {**lists, 'category': [*offered[:at], OPTION, *offered[at:]]}}
        Setting.objects.filter(pk=setting.pk).update(config=config)


def back(apps, schema_editor):
    """The option goes; a cash already marked keeps its word."""
    Setting = apps.get_model('core', 'Setting')
    for setting in Setting.objects.filter(purpose='wc:model', parent_model='cash'):
        lists = (setting.config or {}).get('selectlists') or {}
        if isinstance(lists.get('category'), list):
            config = {**setting.config, 'selectlists': {
                **lists, 'category': [o for o in lists['category'] if _value(o) != OPTION['value']]}}
            Setting.objects.filter(pk=setting.pk).update(config=config)


class Migration(migrations.Migration):

    dependencies = [
        ('transactions', '0068_value_hyphens_choices'),
        ('core', '0095_statement_lines_and_notices'),
    ]

    operations = [migrations.RunPython(forward, back)]
