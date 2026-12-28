"""An installation already running lists the cash values a card payment writes (Bill, 2026-12-27, Q757): the
shipped definition got them, and an upgrade does not load that definition again, so the card form's save was
refused there. No column changes.

As 0069 does for the category: every cash definition (Setting wc:model, parent_model cash) gets the values
its list does not have, at the end. What the company has stays, in its order and with its labels, a value
listed twice included. A list that is missing or empty is left, and a database with no cash definition gets
none made: the init file brings them. A second run finds nothing to add.

Frozen: the values are literals here, as they were in init-bundle.json on this day. Backwards nothing goes:
a cash may hold one of them.
"""
from django.db import migrations

ADDED = {
    'purpose': ('connection-payservice', 'payment'),
    'method': ('card',),
    'status': ('processing', 'failed', 'refunded', 'partially-refunded'),
}


def _value(option):
    return option.get('value') if isinstance(option, dict) else option


def _with(offered, values):
    if not isinstance(offered, list) or not offered:
        return offered
    have = set(map(_value, offered))
    return [*offered, *({'label': v, 'value': v} for v in values if v not in have)]


def forward(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for setting in Setting.objects.filter(purpose='wc:model', parent_model='cash'):
        lists = (setting.config or {}).get('selectlists') or {}
        full = {**lists, **{field: _with(lists[field], values) for field, values in ADDED.items() if field in lists}}
        if full != lists:
            Setting.objects.filter(pk=setting.pk).update(config={**setting.config, 'selectlists': full})


class Migration(migrations.Migration):

    dependencies = [('transactions', '0079_packed_goods_are_packages')]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
