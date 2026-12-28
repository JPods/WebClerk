"""An installed Cash definition lists the status refund-unknown, which a refund with no clear answer from the card
processor now leaves (Bill, 2026-12-28, Q789). Without it a save of such a Cash is refused: its status is on no list.

As 0080: every cash definition (Setting wc:model, parent_model cash) gets the value at the end of its status list. What
the company has stays, in its order and with its labels. A list that is missing or empty is left. A second run finds
nothing to add. Frozen: the value is a literal here. Backwards nothing goes: a cash may hold it.
"""
from django.db import migrations

VALUE = 'refund-unknown'


def forward(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    added = 0
    for setting in Setting.objects.filter(purpose='wc:model', parent_model='cash'):
        lists = setting.config.get('selectlists') if isinstance(setting.config, dict) else None
        offered = lists.get('status') if isinstance(lists, dict) else None
        if not isinstance(offered, list) or not offered:
            continue
        if VALUE in [o.get('value') if isinstance(o, dict) else o for o in offered]:
            continue
        lists = {**lists, 'status': [*offered, {'label': VALUE, 'value': VALUE}]}
        Setting.objects.filter(pk=setting.pk).update(config={**setting.config, 'selectlists': lists})
        added += 1
    if added:
        print(f'  transactions.0084: {added} cash definition(s) now list the status {VALUE}')


class Migration(migrations.Migration):

    dependencies = [('transactions', '0083_the_token_rule_says_what_is_kept')]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
