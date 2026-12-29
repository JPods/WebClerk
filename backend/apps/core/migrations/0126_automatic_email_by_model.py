"""The company profile's config.email.automatic becomes one switch per model (Bill, Q835). It was true or false for
every document. False: all four are off. True or absent: the invoice's is off, the others are on. The switch
config.email.automatic_invoice goes. A block that has its switches already keeps them. The values are written out here,
not read from the schema, so a later change of its defaults does not change what this did."""
from django.db import migrations


def by_model(email):
    """The email block with a switch for each model."""
    was = email.get('automatic', True)
    kept = {k: v for k, v in email.items() if k != 'automatic_invoice'}
    if isinstance(was, dict):
        return kept
    if not isinstance(was, bool):
        raise ValueError(f'The company profile\'s config.email.automatic is {was!r}, not true or false. Correct it, then migrate again.')
    return {**kept, 'automatic': {'invoice': False, 'order': was, 'quote': was, 'cash': was}}


def rewrite(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for pk, config in list(Setting.objects.filter(purpose='wc:company_profile').values_list('pk', 'config')):
        config = config or {}
        email = by_model(config.get('email') or {})
        if email != config.get('email'):
            Setting.objects.filter(pk=pk).update(config={**config, 'email': email})


class Migration(migrations.Migration):
    dependencies = [('core', '0125_workbench_fields_is_retired')]
    operations = [migrations.RunPython(rewrite, migrations.RunPython.noop)]
