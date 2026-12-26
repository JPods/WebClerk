"""A bundle may have no Connection: the record of a file this installation loaded itself (its
shipped set, an upload; purpose bundle-import), which came over none (Bill, 2026-12-26, Q688).
Every other bundle still has one (Bundle.save). Written by hand.
"""
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('sync', '0014_wchq_token_out_of_the_setting')]
    operations = [
        migrations.AlterField(
            model_name='bundle',
            name='connection',
            field=models.ForeignKey(blank=True, db_column='connection_id', null=True,
                                    on_delete=django.db.models.deletion.CASCADE, related_name='bundles',
                                    to='sync.connection'),
        ),
    ]
