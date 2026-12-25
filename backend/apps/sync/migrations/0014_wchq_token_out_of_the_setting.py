"""The token /setup saved in the Setting wc:wchq_connection, which every login reads, moves to the
WC_HQ Connection's encryption, which never leaves the server (D3-04, 2026-12-25). An installation
with no such Connection loses it: nothing read it from the Setting, and /setup gives a new one."""
from django.db import migrations


def move_token(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    Connection = apps.get_model('sync', 'Connection')
    for setting in Setting.objects.filter(purpose='wc:wchq_connection', config__has_key='athena_token'):
        config = dict(setting.config)
        token = config.pop('athena_token')
        conn = Connection.objects.filter(ida='wchq-conn-upstream').order_by('pk').first()
        if token and conn is not None:
            encryption = dict(conn.encryption) if isinstance(conn.encryption, dict) else {}
            encryption.setdefault('athena_token', token)
            Connection.objects.filter(pk=conn.pk).update(encryption=encryption)
        Setting.objects.filter(pk=setting.pk).update(config=config)


class Migration(migrations.Migration):
    dependencies = [('sync', '0013_dt_completed'), ('core', '0102_dt_completed')]
    operations = [migrations.RunPython(move_token, migrations.RunPython.noop)]
