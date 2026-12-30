"""Stock layers, stock movements and site stock are written where the employees read them; those an installed database
holds at level 0, and its unpublished items, are raised (browser pass m21, defect 2).

Stock layers, movements and site stock were written at the column's default, 0, which only an admin and a superuser are
shown. The three models now default to NEW_RECORD_LEVEL (common.models.ServerWritten); the AlterFields say so, and
change no column. A new item was made at 0, "unpublished", so accounting added an item and its page read "Record not
found"; it is now made at UNPUBLISHED_LEVEL (access.new_record_level), which every employee reads and nobody outside
the company does. The data step raises the rows already written.

How it tells them apart:
- A layer, a movement or a site stock row is written by the server only, and 0 is the only level it was ever written
  at; no screen sets the level of one. Each of them at 0 is one the server wrote there by default.
- An item at 0 is an item nobody has published: 0 was what "unpublished" was stored as, for every new item. It stays
  unpublished at the new level: no customer, vendor, rep or visitor reads it, as before. An item an admin meant to hide
  from the employees as well was stored the same way and cannot be told from the others; it is raised with them, and
  the admin sets it back to 0.
A row at any other level is left as it is.

Additive: only security_level changes, only from 0, and no row is made or removed. Twice-safe: the second run finds none
at 0. Reverse does nothing: once raised, a row cannot be told from one set to that level by hand.
"""
from django.db import migrations, models

from common.levels import NEW_RECORD_LEVEL, UNPUBLISHED_LEVEL


def forward(apps, schema_editor):
    apps.get_model('products', 'InventoryLayer')._base_manager.filter(security_level=0).update(security_level=NEW_RECORD_LEVEL)
    apps.get_model('products', 'InventoryMovement')._base_manager.filter(security_level=0).update(security_level=NEW_RECORD_LEVEL)
    apps.get_model('products', 'SiteInventory')._base_manager.filter(security_level=0).update(security_level=NEW_RECORD_LEVEL)
    apps.get_model('products', 'Item')._base_manager.filter(security_level=0).update(security_level=UNPUBLISHED_LEVEL)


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
