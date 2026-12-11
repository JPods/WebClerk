from django.db import migrations


# Bill, 2026-12-11: adding a phone to a contact, "type does not have a select list. cannot save."
# The type (phone.name) and the country code were typed free; "United States" as a country code
# overran the column. Each takes a list in the phone definition (config.selectlists), and a new
# phone is born with country code +1 (config.defaults.fields, readme 106). A best guess for
# review; a company that already has a list or a default keeps it. Frozen literal: the bundles
# carry the same.
NAME = ['main', 'cell', 'office', 'home', 'fax', 'other']
COUNTRY_CODE = [
    ('+1', '+1 United States, Canada'),
    ('+52', '+52 Mexico'),
    ('+44', '+44 United Kingdom'),
    ('+49', '+49 Germany'),
    ('+33', '+33 France'),
    ('+34', '+34 Spain'),
    ('+39', '+39 Italy'),
    ('+61', '+61 Australia'),
    ('+81', '+81 Japan'),
    ('+86', '+86 China'),
    ('+91', '+91 India'),
    ('+55', '+55 Brazil'),
]


def forward(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for setting in Setting.objects.filter(purpose='wc:model', parent_model='phone'):
        config = dict(setting.config or {})
        lists = dict(config.get('selectlists') or {})
        if not lists.get('name'):
            lists['name'] = [{'value': v, 'label': v} for v in NAME]
        if not lists.get('country_code'):
            lists['country_code'] = [{'value': v, 'label': label} for v, label in COUNTRY_CODE]
        config['selectlists'] = lists
        defaults = dict(config.get('defaults') or {})
        fields = dict(defaults.get('fields') or {})
        listed = {o.get('value') if isinstance(o, dict) else o for o in lists['country_code']}
        if not fields.get('country_code') and '+1' in listed:
            fields['country_code'] = '+1'
        defaults['fields'] = fields
        defaults.setdefault('formatting', {})
        config['defaults'] = defaults
        Setting.objects.filter(pk=setting.pk).update(config=config)


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0089_status_at_birth'),
    ]

    operations = [
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
