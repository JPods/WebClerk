"""What an installation is given is made by seeds and bundles, not through the door, so it kept the
column's default, 0, and only an admin could read it. New rows are made at 1 (common.levels). No SQL."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [('docs', '0012_dt_completed')]

    operations = [
        migrations.AlterField(
            model_name='tag', name='security_level',
            field=models.IntegerField(blank=True, db_index=True, default=1, help_text='Security level or classification'),
        ),
    ]
