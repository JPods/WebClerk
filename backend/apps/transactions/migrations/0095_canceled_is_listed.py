"""An installed company may choose canceled on a payment (cash), a receipt, an invoice, a quote and a purchase
(walk-through list, 2026-12-29). The server already takes it as one of the three ways a document is ended
(validate_status.GONE: void, delete, canceled) and the owner's rule speaks of canceling (Q849), but those five
lists offered only void and delete. The shipped packages gained it in adcc7ceb; this carries it to a database that is
running. An order, a workorder and a requisition had it.

As 0093 did: each of the five definitions (Setting wc:model) gets the one value at the end of its status lists
(selectlists.status, and behaviors.status.options where an installation still holds that older copy) when the list
does not have it. Everything the company has stays: its values, their order and their labels. A missing or empty
list, which takes any status, is left. No document changes. A second run adds nothing.

The older copy, behaviors.status.options, is not removed here. A screen reads it when the definition has no
selectlists.status (frontend fieldBehaviorsOf), and the settings screens show it, so it is not proven unread on a
database a company has changed.

Backwards nothing goes (the reverse is a no-op): a document may hold canceled.
"""
from django.db import migrations

VALUE = 'canceled'
MODELS = ('cash', 'receipt', 'invoice', 'quote', 'purchase')


def _value(option):
    return option.get('value') if isinstance(option, dict) else option


def add(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    seen = added = 0
    for setting in Setting.objects.filter(purpose='wc:model', parent_model__in=MODELS).order_by('pk'):
        config = setting.config if isinstance(setting.config, dict) else {}
        behaviors = config.get('behaviors')
        behavior = behaviors.get('status') if isinstance(behaviors, dict) else None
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
        print(f'\n  canceled: {seen} status list(s) read, {added} value(s) added')


class Migration(migrations.Migration):

    dependencies = [('transactions', '0094_restate_lines_of_an_adjustment'),
                    ('core', '0129_inventory_adjustment_for_an_installation')]

    operations = [migrations.RunPython(add, migrations.RunPython.noop)]
