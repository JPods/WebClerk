"""The stored role lists are brought to the rulings: access.as_ruled, the one statement of them
(S2-001, L2c-022; Q562, Q571, Q628, Q650, Q656), which also wrote the shipped bundles and a new
install's defaults.

What a role loses is not lost from sight (int1 review 5). For every definition it changes, this
migration

- prints the model, each role, and the leaves that role lost; an agent list it widened (Q670:
  an agent views figures as staff) with what it was; and an agent list it left alone because
  the company wrote it;
- writes one Log row (purpose audit, action access_narrowed, model_name the model, record_id the
  definition's Setting id) whose config.changes is {role: [leaves]} and whose
  config.details.access_before is the whole access as it stood. An admin reads it in the log
  list; a grant the company made on purpose is put back by hand from it, where a ruling allows.

Safe to run again: as_ruled changes nothing the second time, so nothing is printed or written.

ONE WAY. The reverse does nothing and says so. A set used only by narrowed roles is cut in place,
and putting the old lists back would reopen what the rulings closed; the previous lists are in
the Log rows above for whoever must restore one.
"""
import time
import uuid

from django.db import migrations

LOG_PURPOSE, LOG_ACTION = 'audit', 'access_narrowed'


def forward(apps, schema_editor):
    from apps.core.services.access import agent_lists_left, as_ruled
    Setting = apps.get_model('core', 'Setting')
    Log = apps.get_model('core', 'Log')
    now = int(time.time() * 1000)                                  # UTC epoch ms, as every dt_ is
    # __gt='' and not exclude(''): parent_model may be null, and a Log row's model_name may not.
    for setting in Setting.objects.filter(purpose='wc:model', parent_model__gt='').order_by('parent_model'):
        config = setting.config if isinstance(setting.config, dict) else {}
        held = config.get('access')
        if not isinstance(held, dict):
            continue
        access, removed = as_ruled(setting.parent_model, held)
        if access == held:
            continue
        was, held_now = [(held.get('roles') or {}).get('agent'), (access.get('roles') or {}).get('agent')]
        if was != held_now and isinstance(was, dict) and isinstance(held_now, dict):
            print(f'  core.0105 {setting.parent_model}: agent views {held_now.get("view")}, edits {held_now.get("edit")} '
                  f'(was {was.get("view")}, {was.get("edit")})')
        for kind, paths in agent_lists_left(setting.parent_model, held):
            print(f'  core.0105 {setting.parent_model}: agent {kind} list left as the company wrote it '
                  f'({len(paths)} entries: {", ".join(map(str, paths[:4]))}{" …" if len(paths) > 4 else ""})')
        for role, leaves in sorted(removed.items()):
            print(f'  core.0105 {setting.parent_model}: {role} loses {len(leaves)}: {", ".join(leaves)}')
        entry = Log.objects.create(
            uuid=uuid.uuid4(), purpose=LOG_PURPOSE, action=LOG_ACTION,
            model_name=setting.parent_model, record_id=setting.pk,
            config={'name': f'{setting.parent_model}: role lists narrowed to the rulings (core migration 0105)',
                    'changes': removed, 'details': {'access_before': held}},
            refs={'actor': {'kind': 'system', 'source': 'migration core.0105'}},
            dt_created=now, dt_modified=now)
        Log.objects.filter(pk=entry.pk).update(ida=str(entry.pk))
        Setting.objects.filter(pk=setting.pk).update(config={**config, 'access': access})


def backward(apps, schema_editor):
    print('  core.0105 is one way: no role list was changed back. The lists as they stood are in the '
          f'Log rows with purpose {LOG_PURPOSE}, action {LOG_ACTION}.')


class Migration(migrations.Migration):

    dependencies = [('core', '0104_lists_drop_columns_no_record_carries')]

    operations = [migrations.RunPython(forward, backward)]
