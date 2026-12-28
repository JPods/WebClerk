"""A customer does not read a login's authority flags or the company's backup copy on their own contact,
nor a vendor a project's budget and notes (S2-001, remainder).

The sets the release wrote gave them. This takes those leaves out of them: '@customer_view', '@all', and
the copies the release made of either. A set that staff or a rep read too is left whole for them, and the
outside role is pointed at a copy without the leaves. A set the company named, and a list that names its
leaves, are the company's own: left alone, and printed so an owner can decide. Safe to run again. The
reverse does nothing. Frozen: the leaves, the roles and the names are literals here.
"""
from django.db import migrations

INTERNAL = {
    'contact': ('role', 'is_staff', 'is_superuser', 'security_level', 'last_login', 'password', 'config.backup'),
    'project': ('logistics.budget', 'logistics.notes'),
}
OUTSIDE = ('customer', 'buyer', 'vendor', 'manufacturer', 'assignee', 'guest')
RELEASE_SETS = ('customer_view', 'all')
KINDS = ('cost', 'margin', 'commission', 'process', 'landed')


def is_internal(model, leaf):
    return any(leaf == held or str(leaf).startswith(f'{held}.') for held in INTERNAL.get(model, ()))


def the_releases(name):
    """True for a set the release wrote: one it named, or the narrowed copy it made of one."""
    base, found, lacks = name.partition('_less_')
    return base in RELEASE_SETS and (not found or all(kind in KINDS for kind in lacks.split('_')))


def _lists(block):
    """The block's view and edit lists that are lists."""
    return {kind: block[kind] for kind in ('view', 'edit') if isinstance(block, dict) and isinstance(block.get(kind), list)}


def without_internal(model, access):
    """``(access, notes)``: a stored access dict without the internal leaves in the release's own sets for
    the outside roles, and a line for each role that lost them or whose list was left alone."""
    roles, sets = access.get('roles'), access.get('sets') or {}
    if model not in INTERNAL or not isinstance(roles, dict):
        return access, []
    roles = {role: dict(block) if isinstance(block, dict) else block for role, block in roles.items()}
    sets, notes = dict(sets), []
    for name in sorted(sets):
        held = [m for m in sets[name] if is_internal(model, m)] if isinstance(sets[name], list) else []
        using = [role for role, block in roles.items() if any(f'@{name}' in paths for paths in _lists(block).values())]
        outside = sorted(role for role in using if role in OUTSIDE)
        if not held or not outside:
            continue
        if not the_releases(name):
            notes.append(f'{model}: {", ".join(outside)} still read {", ".join(held)} through the '
                         f"company's own set @{name}, left as the company wrote it")
            continue
        kept = [m for m in sets[name] if m not in held]
        if len(outside) == len(using):
            sets[name] = kept
        else:
            sets[f'{name}_less_internal'] = kept
            for role in outside:
                for kind, paths in _lists(roles[role]).items():
                    roles[role][kind] = [f'@{name}_less_internal' if p == f'@{name}' else p for p in paths]
        notes.append(f'{model}: {", ".join(outside)} no longer read {", ".join(held)}')
    for role in OUTSIDE:
        named = [p for paths in _lists(roles.get(role)).values() for p in paths if is_internal(model, p)]
        if named:
            notes.append(f'{model}: {role} still reads {", ".join(dict.fromkeys(named))}, named on its own list, '
                         'left as the company wrote it')
    return ({**access, 'roles': roles, 'sets': sets} if sets != (access.get('sets') or {}) else access), notes


def forward(apps, schema_editor):
    from apps.core.services.access import clear_cache
    Setting = apps.get_model('core', 'Setting')
    changed = 0
    for s in Setting.objects.filter(purpose='wc:model', parent_model__in=list(INTERNAL)).order_by('parent_model', 'pk'):
        held = s.config.get('access') if isinstance(s.config, dict) else None
        if not isinstance(held, dict):
            continue
        access, notes = without_internal(s.parent_model, held)
        for note in notes:
            print(f'  core.0122 {note}')
        if access != held:
            Setting.objects.filter(pk=s.pk).update(config={**s.config, 'access': access})
            changed += 1
    print(f'  core.0122 definitions changed: {changed}')
    clear_cache()


class Migration(migrations.Migration):
    dependencies = [('core', '0121_rep_works_a_checklist_on_their_documents')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
