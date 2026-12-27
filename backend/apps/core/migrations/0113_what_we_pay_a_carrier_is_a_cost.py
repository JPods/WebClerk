"""What a carrier charges us is held from everyone outside the company; a rep reads it
(access.figure_kind; Q562, Q741). A document keeps it in shipping.costs, and the stored
lists of a definition narrowed before the rule knew these leaves still name them. This takes them out
of a set only held roles use, and of a held role's own list. A set the company named itself and shares with its staff is left alone and printed (Q706).

As core 0105, it prints what each role loses and keeps the access as it stood in a Log row. Safe to run
again; one way. Frozen: the leaves are literals here.
"""
import time
import uuid

from django.db import migrations

MODELS = ('order', 'invoice', 'quote', 'workorder')
LEAVES = frozenset(f'shipping.costs.{leaf}'
                   for leaf in ('actual', 'estimated', 'freight', 'fuel_surcharge', 'insurance', 'handling'))


def narrowed(model, held):
    """(access without the leaves for who is held from cost, {role: leaves lost}, [(set, role) left alone])."""
    from apps.core.services.access import figures_held_from
    sets = dict(held.get('sets') or {})
    roles = {r: dict(b) if isinstance(b, dict) else b for r, b in (held.get('roles') or {}).items()}
    outside = {r for r in roles if 'freight' in figures_held_from(r, model)}
    users = {}
    for role, block in roles.items():
        for kind in ('view', 'edit'):
            paths = block.get(kind) if isinstance(block, dict) else None
            for path in paths if isinstance(paths, list) else []:
                if isinstance(path, str) and path.startswith('@'):
                    users.setdefault(path[1:], set()).add(role)
    lost, left = {}, []
    for name, members in list(sets.items()):
        there = LEAVES.intersection(members) if isinstance(members, list) else ()
        if not there:
            continue
        using = users.get(name, set())
        if using and using <= outside:
            sets[name] = [m for m in members if m not in LEAVES]
            for role in using & outside:
                lost.setdefault(role, set()).update(there)
        else:
            left += [(name, role) for role in sorted(using & outside)]
    for role in outside:
        block = roles[role]
        for kind in ('view', 'edit'):
            paths = block.get(kind) if isinstance(block, dict) else None
            there = LEAVES.intersection(p for p in paths if isinstance(p, str)) if isinstance(paths, list) else ()
            if there:
                block[kind] = [p for p in paths if p not in LEAVES]
                lost.setdefault(role, set()).update(there)
    access = {**held, 'roles': roles, **({'sets': sets} if 'sets' in held else {})}
    return access, {role: sorted(leaves) for role, leaves in lost.items()}, left


def forward(apps, schema_editor):
    from apps.core.services.access import clear_cache
    Setting, Log = apps.get_model('core', 'Setting'), apps.get_model('core', 'Log')
    now = int(time.time() * 1000)                                  # UTC epoch ms
    for model in MODELS:
        for s in Setting.objects.filter(purpose='wc:model', parent_model__iexact=model):
            held = s.config.get('access') if isinstance(s.config, dict) else None
            if not isinstance(held, dict) or not isinstance(held.get('roles'), dict):
                continue
            access, lost, left = narrowed(model, held)
            for name, role in left:
                print(f'  core.0113 {model}: set {name}, shared with staff, left as the company wrote it; {role} reads '
                      f'what a carrier charges us')
            if access == held:
                continue
            for role, leaves in sorted(lost.items()):
                print(f'  core.0113 {model}: {role} loses {len(leaves)}: {", ".join(leaves)}')
            entry = Log.objects.create(
                uuid=uuid.uuid4(), purpose='audit', action='access_narrowed', model_name=model, record_id=s.pk,
                config={'name': f'{model}: what a carrier charges us stays inside (core migration 0113)',
                        'changes': lost, 'details': {'access_before': held}},
                refs={'actor': {'kind': 'system', 'source': 'migration core.0113'}}, dt_created=now, dt_modified=now)
            Log.objects.filter(pk=entry.pk).update(ida=str(entry.pk))
            Setting.objects.filter(pk=s.pk).update(config={**s.config, 'access': access})
    clear_cache()


class Migration(migrations.Migration):
    # The other apps' changes to stored definitions of the same release come first, in the order they were made.
    dependencies = [('core', '0112_rep_reads_named_settings'), ('docs', '0015_checklist_purposes'),
                    ('products', '0034_serial_dates_are_epoch_ms'), ('sync', '0017_encrypt_connection_keys')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
