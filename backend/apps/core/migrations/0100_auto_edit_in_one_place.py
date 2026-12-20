"""A person's choice to open forms for editing has one home, config.ui.detail.auto_edit (2026-12-20).

The record form read prefs.layout.detail.auto_edit, which no schema names and no screen writes. It reads
config.ui now, with its default (true). A choice saved in prefs moves there, so a person who turned it off
keeps it off; one already in config.ui stands.
"""
from django.db import migrations


def move(apps, schema_editor):
    Contact = apps.get_model('core', 'Contact')
    rows = Contact.objects.filter(prefs__layout__detail__has_key='auto_edit')
    for pk, prefs, config in list(rows.values_list('pk', 'prefs', 'config')):
        saved = prefs['layout']['detail'].pop('auto_edit')
        if not prefs['layout']['detail']:
            del prefs['layout']['detail']
        if not prefs['layout']:
            del prefs['layout']
        config = config or {}
        if isinstance(saved, bool):
            config.setdefault('ui', {}).setdefault('detail', {}).setdefault('auto_edit', saved)
        Contact.objects.filter(pk=pk).update(prefs=prefs, config=config)


class Migration(migrations.Migration):
    dependencies = [('core', '0099_alice_log_names_the_money')]
    operations = [migrations.RunPython(move, migrations.RunPython.noop)]
