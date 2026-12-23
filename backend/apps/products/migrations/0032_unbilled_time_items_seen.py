"""Holiday, PTO, Training, Promo and Admin are seen by the employee roles (time acceptance run F1).

The seed made them at security level 0, which no employee role sees, so nobody but an admin could
log PTO on My Week. They take level 1, as every other item. Only those still at 0 change.
"""
from django.db import migrations

UNBILLED = ('SVC-HOLIDAY', 'SVC-PTO', 'SVC-TRAINING', 'SVC-PROMO', 'SVC-ADMIN')


def forward(apps, schema_editor):
    Item = apps.get_model('products', 'Item')
    Item.objects.filter(sku__in=UNBILLED, security_level=0).update(security_level=1)


class Migration(migrations.Migration):

    dependencies = [
        ('products', '0031_value_hyphens_choices'),
    ]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
