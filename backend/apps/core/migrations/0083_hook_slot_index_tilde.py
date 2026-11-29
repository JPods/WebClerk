"""The one-active-report-per-slot index reads hook points as <model>~<verb>_<pre|post> (Bill,
2026-11-29: a tilde joins a model and its verb). It matched the old dot form, so a slot in the new
form was unguarded. Run manage.py rewrite_hook_points --apply for stored points."""
from django.db import migrations

SLOT = r"(config->'hooks'->>'point')"


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0082_links_refresh_one_open_entry'),
    ]

    operations = [
        migrations.RunSQL(
            sql=("DROP INDEX IF EXISTS reports_one_active_hook_per_slot; "
                 f"CREATE UNIQUE INDEX reports_one_active_hook_per_slot ON reports ({SLOT}) "
                 f"WHERE is_active AND {SLOT} ~ '^\\w+~\\w+_(pre|post)$';"),
            reverse_sql=("DROP INDEX IF EXISTS reports_one_active_hook_per_slot; "
                         f"CREATE UNIQUE INDEX reports_one_active_hook_per_slot ON reports ({SLOT}) "
                         f"WHERE is_active AND {SLOT} ~ '^\\w+\\.\\w+_(pre|post)$';"),
        ),
    ]
