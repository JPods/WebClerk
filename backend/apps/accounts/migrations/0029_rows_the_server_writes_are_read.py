"""GL rows, journal batches and erosion rows are written where the employees read them, and those an installed
database holds at level 0 are raised (browser pass m21, defect 2).

The journal wrote every GL row, batch and erosion row at the column's default, 0, which only an admin and a superuser
are shown: accounting posted an entry and the GL Journal listed none of its rows, so Reverse entry answered "Record not
found". The three models now default to NEW_RECORD_LEVEL (common.models.ServerWritten); the AlterFields say so, and
change no column. The data step raises the rows already written.

How it tells them apart: a row of these three models is written by the server only, and 0 is the only level it was ever
written at; no screen and no command sets the level of one, and a posted GL row refuses every save. So each of them at 0
is one the server wrote there by default. A row at any other level was set by a person and is left as it is.

Additive: only security_level changes, only from 0, and no row is made or removed. Twice-safe: the second run finds none
at 0. Reverse does nothing: once raised, a row the server wrote cannot be told from one set to that level by hand.
"""
from django.db import migrations, models

from common.levels import NEW_RECORD_LEVEL


def forward(apps, schema_editor):
    apps.get_model('accounts', 'GlJournal')._base_manager.filter(security_level=0).update(security_level=NEW_RECORD_LEVEL)
    apps.get_model('accounts', 'JournalBatch')._base_manager.filter(security_level=0).update(security_level=NEW_RECORD_LEVEL)
    apps.get_model('accounts', 'Erosion')._base_manager.filter(security_level=0).update(security_level=NEW_RECORD_LEVEL)


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0028_installed_rows_can_be_read'),
    ]

    operations = [
        migrations.AlterField(
            model_name='erosion',
            name='security_level',
            field=models.IntegerField(blank=True, db_index=True, default=1, help_text='Security level or classification'),
        ),
        migrations.AlterField(
            model_name='gljournal',
            name='security_level',
            field=models.IntegerField(blank=True, db_index=True, default=1, help_text='Security level or classification'),
        ),
        migrations.AlterField(
            model_name='journalbatch',
            name='security_level',
            field=models.IntegerField(blank=True, db_index=True, default=1, help_text='Security level or classification'),
        ),
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
