from django.db import migrations, models

# Alice Sweep (Bill, 2026-11-28; apps/core/services/links_sync.py). A record whose fields other
# records copy into refs.links goes on her stack as a Pending, purpose links_refresh: one open entry
# per record, so a second change merges into it and two saves at once cannot stack two. The purpose
# joins the pending definition's list, which core 0041 wrote from Pending.PURPOSES.

PURPOSE = 'links_refresh'
LABEL = "Links — a record changed that other records copy; Alice's sweep rewrites the copies"


def list_the_purpose(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for s in Setting.objects.filter(purpose='wc:model', parent_model='pending'):
        config = dict(s.config or {})
        lists = dict(config.get('selectlists') or {})
        options = lists.get('purpose')
        if not isinstance(options, list):
            continue
        if any((o.get('value') if isinstance(o, dict) else o) == PURPOSE for o in options):
            continue
        lists['purpose'] = options + [{'value': PURPOSE, 'label': LABEL}]
        config['selectlists'] = lists
        Setting.objects.filter(pk=s.pk).update(config=config)


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0081_campaigns_are_the_source_name_list'),
    ]

    operations = [
        migrations.AddConstraint(
            model_name='pending',
            constraint=models.UniqueConstraint(
                condition=models.Q(('dt_processed', 0), ('purpose', PURPOSE)),
                fields=('model_name', 'record_id'), name='uniq_pending_links_refresh_open'),
        ),
        migrations.RunPython(list_the_purpose, migrations.RunPython.noop),
    ]
