"""A rep creates no invoice (Q669, Bill 2026-12-25: "rep no"). The door now asks the create right
of every command that makes an invoice, and the shipped definition gave a rep that right.
access.as_ruled, the one statement of the role rules, takes it away; this brings a stored
invoice definition to it, for a database where core 0105 and 0108 ran before the rule said so
(on a new one they have already done it and this finds nothing). What changes is printed.

Safe to run again. The reverse does nothing: giving the right back would reopen what was ruled.
"""
from django.db import migrations


def forward(apps, schema_editor):
    from apps.core.services.access import REP_CREATES_NO, as_ruled, clear_cache
    Setting = apps.get_model('core', 'Setting')
    for setting in Setting.objects.filter(purpose='wc:model', parent_model__in=sorted(REP_CREATES_NO)):
        config = setting.config if isinstance(setting.config, dict) else {}
        held = config.get('access')
        if not isinstance(held, dict):
            continue
        access, removed = as_ruled(setting.parent_model, held)
        if access == held:
            continue
        for role, leaves in sorted(removed.items()):
            print(f'  core.0109 {setting.parent_model}: {role} loses {len(leaves)}: {", ".join(leaves)}')
        Setting.objects.filter(pk=setting.pk).update(config={**config, 'access': access})
    clear_cache()


class Migration(migrations.Migration):
    dependencies = [('core', '0108_agent_views_figures_as_staff')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
