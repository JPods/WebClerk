"""The admin tool "GL Journal Export" goes (Bill, 2026-12-20, Q438: the period sent to accounting follows the
closes). It asked for a UTC calendar month, was never on the admin tools' allowlist, so it could not run, and its
command is gone. The books are sent from "Close the books". No other record changes.
"""
from django.db import migrations


def forward(apps, schema_editor):
    apps.get_model('core', 'Report').objects.filter(ida='admin-tool-gl-journal-export',
                                                    config__command='gl_journal_export').delete()


class Migration(migrations.Migration):

    dependencies = [('accounts', '0024_books_close_through_a_date'), ('core', '0099_alice_log_names_the_money')]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
