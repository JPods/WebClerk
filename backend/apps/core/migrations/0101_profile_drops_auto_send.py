"""The company profile's config.email.auto_send goes (Bill, 2026-12-20, Q449). Nothing read it, and it said
false beside the switch that decides, config.email.automatic. No other key and no other record changes."""
from django.db import migrations


def drop(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for pk, config in list(Setting.objects.filter(purpose='wc:company_profile', config__email__has_key='auto_send')
                           .values_list('pk', 'config')):
        del config['email']['auto_send']
        Setting.objects.filter(pk=pk).update(config=config)


class Migration(migrations.Migration):
    dependencies = [('core', '0100_auto_edit_in_one_place')]
    operations = [migrations.RunPython(drop, migrations.RunPython.noop)]
