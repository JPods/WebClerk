"""An agent views cost, margin and price as staff does, on documents too (Q670, Bill 2026-12-25:
"Q656 Alice needs price and cost, she is like staff"). Core 0105 pointed the agent's lists at
narrowed copies of the sets ('@all_less_cost_margin'); access.as_ruled, the one statement of the
role rules, now points them back at the sets themselves, and this brings the stored definitions
to it. Only a pointer the rule made is moved: an agent list that names its leaves is left as its
company wrote it. Nothing else in a definition changes unless it had drifted from the rule, and
what a role would lose is printed as 0105 prints it. An agent list its company wrote itself (its
own leaves, or a set of its own naming such as all_less_private) is left alone, and each such
list on a definition this migration changes is printed.

Safe to run again: as_ruled changes nothing the second time. The reverse does nothing.
"""
from django.db import migrations


def forward(apps, schema_editor):
    from apps.core.services.access import agent_lists_left, as_ruled, clear_cache
    Setting = apps.get_model('core', 'Setting')
    for setting in Setting.objects.filter(purpose='wc:model').exclude(parent_model='').order_by('parent_model'):
        config = setting.config if isinstance(setting.config, dict) else {}
        held = config.get('access')
        if not isinstance(held, dict):
            continue
        access, removed = as_ruled(setting.parent_model, held)
        if access == held:
            continue
        was, now = [(held.get('roles') or {}).get('agent'), (access.get('roles') or {}).get('agent')]
        if was != now and isinstance(was, dict) and isinstance(now, dict):
            print(f'  core.0108 {setting.parent_model}: agent views {now.get("view")}, edits {now.get("edit")} '
                  f'(was {was.get("view")}, {was.get("edit")})')
        for kind, paths in agent_lists_left(setting.parent_model, held):
            print(f'  core.0108 {setting.parent_model}: agent {kind} list left as the company wrote it '
                  f'({len(paths)} entries: {", ".join(map(str, paths[:4]))}{" …" if len(paths) > 4 else ""})')
        for role, leaves in sorted(removed.items()):
            print(f'  core.0108 {setting.parent_model}: {role} loses {len(leaves)}: {", ".join(leaves)}')
        Setting.objects.filter(pk=setting.pk).update(config={**config, 'access': access})
    clear_cache()


class Migration(migrations.Migration):
    dependencies = [('core', '0107_cost_log_access_leaves')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
