"""What an installation is given is made by seeds and bundles, not through the door, so it kept the
column's default, 0, and only an admin could read it. New rows are made at 1 (common.levels). No SQL.

The Settings that earlier migrations made are raised only in a new database, one with no contact in it:
in a company's database a level may be somebody's choice, and a person decides."""
from django.db import migrations, models


def raise_in_a_new_database(apps, schema_editor):
    if not apps.get_model('core', 'Contact').objects.exists():
        apps.get_model('core', 'Setting').objects.filter(security_level=0).update(security_level=1)


class Migration(migrations.Migration):

    dependencies = [('core', '0110_order_cancel_leaf')]

    operations = [
        migrations.AlterField(
            model_name='setting', name='security_level',
            field=models.IntegerField(blank=True, db_index=True, default=1, help_text='Security level or classification'),
        ),
        migrations.AlterField(
            model_name='report', name='security_level',
            field=models.IntegerField(blank=True, db_index=True, default=1, help_text='Security level or classification'),
        ),
        migrations.RunPython(raise_in_a_new_database, migrations.RunPython.noop),
    ]
