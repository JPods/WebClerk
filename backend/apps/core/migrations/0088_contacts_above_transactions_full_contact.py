from django.db import migrations


# Bill, 2026-12-09: "In the add customer dialog, move contacts panel up above tranactions panel"
# and "replace the 4-field + add contact dialog with the full contact dialog so phone, email,
# address... can be entered". Every form that shows both panels lists contacts first; a contact
# has no add card, so + add makes it and opens its own window. layouts.json and the bundles
# carry the same.

def forward(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for setting in Setting.objects.filter(purpose='wc:model'):
        config = setting.config or {}
        layout = config.get('layout') or {}
        changed = False
        for form in (layout.get('form') or {}).values():
            sections = form.get('sections') if isinstance(form, dict) else None
            if not isinstance(sections, list):
                continue
            at = {s.get('content'): i for i, s in enumerate(sections)
                  if isinstance(s, dict) and s.get('type') == 'panel'}
            if 'contacts' in at and 'transactions' in at and at['contacts'] > at['transactions']:
                sections.insert(at['transactions'], sections.pop(at['contacts']))
                changed = True
        card = layout.get('card')
        if setting.parent_model == 'contact' and isinstance(card, dict) and 'add' in card:
            del card['add']
            changed = True
        if changed:
            Setting.objects.filter(pk=setting.pk).update(config=config)


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0087_on_hold_label'),
    ]

    operations = [
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
