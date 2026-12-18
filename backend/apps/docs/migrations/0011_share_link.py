import django.db.models.deletion
from django.db import migrations, models


# A private link to one document for a person without a login (Bill, 2026-12-17). The table, and
# the document form's "share" tab in the layout each installation keeps; layouts.json and the
# bundles carry the same tab.

def add_tab(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for setting in Setting.objects.filter(purpose='wc:model', parent_model='document'):
        config = setting.config or {}
        changed = False
        for form in ((config.get('layout') or {}).get('form') or {}).values():
            sections = form.get('sections') if isinstance(form, dict) else None
            for section in sections if isinstance(sections, list) else []:
                tabs = section.get('tabs') if isinstance(section, dict) and section.get('type') == 'tabs' else None
                if isinstance(tabs, list) and not any(isinstance(t, dict) and t.get('content') == 'share' for t in tabs):
                    tabs.append({'label': 'share', 'content': 'share'})
                    changed = True
        if changed:
            Setting.objects.filter(pk=setting.pk).update(config=config)


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0091_action_project_lookup'),
        ('docs', '0010_question_background_in_config'),
    ]

    operations = [
        migrations.CreateModel(
            name='ShareLink',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('token_hash', models.CharField(help_text='sha256 of the token. The token itself is never stored.', max_length=64, unique=True)),
                ('made_for', models.CharField(help_text='Who it is for: a name or an email, as typed', max_length=200)),
                ('reason', models.CharField(help_text='Why it was made', max_length=500)),
                ('made_by', models.BigIntegerField(help_text='Contact id of the person who made it')),
                ('dt_created', models.BigIntegerField(help_text='UTC epoch ms')),
                ('dt_expires', models.BigIntegerField(help_text='UTC epoch ms; 23:59 company time on its last day')),
                ('max_openings', models.PositiveIntegerField(blank=True, help_text='Empty = no limit', null=True)),
                ('openings', models.PositiveIntegerField(default=0)),
                ('dt_last_opened', models.BigIntegerField(default=0, help_text='UTC epoch ms; 0 = never')),
                ('dt_cancelled', models.BigIntegerField(default=0, help_text='UTC epoch ms; 0 = not cancelled')),
                ('cancelled_by', models.BigIntegerField(blank=True, null=True)),
                ('document', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='share_links', to='docs.document')),
            ],
            options={
                'db_table': 'document_share_links',
            },
        ),
        migrations.RunPython(add_tab, migrations.RunPython.noop),
    ]
