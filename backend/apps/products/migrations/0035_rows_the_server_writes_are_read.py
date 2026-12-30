"""Stock layers, stock movements and site stock are written where the employees read them, and those an installed
database holds at level 0 are raised (browser pass m21, defect 2).

Stock layers, movements and site stock were written at the column's default, 0, which only an admin and a superuser are
shown. The three models now default to NEW_RECORD_LEVEL (common.models.ServerWritten); the AlterFields say so, and
change no column. The data step raises the rows already written.

How it tells them apart: a layer, a movement or a site stock row is written by the server only, and 0 is the only level
it was ever written at; no screen sets the level of one. Each of them at 0 is one the server wrote there by default.
A row at any other level is left as it is.

Items are not touched (Bill, 2026-12-30, Q889: an item is "set to 0 when it is unpublished. Should be viewable by
production and admin"). An item at 0 is an item nobody has published, and it stays there: production, an admin and a
superuser read it (access.level_q), and it is published by raising its level.

Additive: only security_level changes, only from 0, and no row is made or removed. Twice-safe: the second run finds none
at 0. Reverse does nothing: once raised, a row cannot be told from one set to that level by hand.
"""
from django.db import migrations, models

from common.levels import NEW_RECORD_LEVEL


def forward(apps, schema_editor):
    apps.get_model('products', 'InventoryLayer')._base_manager.filter(security_level=0).update(security_level=NEW_RECORD_LEVEL)
    apps.get_model('products', 'InventoryMovement')._base_manager.filter(security_level=0).update(security_level=NEW_RECORD_LEVEL)
    apps.get_model('products', 'SiteInventory')._base_manager.filter(security_level=0).update(security_level=NEW_RECORD_LEVEL)


class Migration(migrations.Migration):

    dependencies = [
        ('products', '0034_serial_dates_are_epoch_ms'),
    ]

    operations = [
        migrations.AlterField(
            model_name='inventorylayer',
            name='security_level',
            field=models.IntegerField(blank=True, db_index=True, default=1, help_text='Security level or classification'),
        ),
        migrations.AlterField(
            model_name='inventorymovement',
            name='security_level',
            field=models.IntegerField(blank=True, db_index=True, default=1, help_text='Security level or classification'),
        ),
        migrations.AlterField(
            model_name='siteinventory',
            name='security_level',
            field=models.IntegerField(blank=True, db_index=True, default=1, help_text='Security level or classification'),
        ),
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
