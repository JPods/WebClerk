"""The landed costs on a document (freight, duty, handling, vat, and what is not yet spread) are what
the company pays, and no role outside it reads them. A customer is charged totals.shipping, tax and other.

The sets the release wrote gave them to a customer, a buyer and a rep on orders and invoices. This takes
them out of those sets: '@customer_view', '@all', and the copies the release made of either
('all_less_cost_margin'). A set that staff read too is left whole for them, and the outside role is
pointed at a copy without the leaves. A set the company named, and a list that names its leaves, are the
company's own: left alone, and printed so an owner can decide. Buying documents are not touched: the
cost on them is the vendor's own price. Safe to run again. The reverse does nothing.
Frozen: the leaves, the roles and the names are literals here.
"""
from django.db import migrations

LANDED = ('freight', 'duty', 'handling', 'vat', 'unallocated')
OUTSIDE = ('customer', 'buyer', 'rep', 'vendor', 'manufacturer', 'assignee', 'guest')
BUYING = ('purchase', 'purchase_line', 'receipt', 'receipt_line', 'requisition', 'requisition_line')
RELEASE_SETS = ('customer_view', 'all')
KINDS = ('cost', 'margin', 'commission', 'process')


def is_landed(leaf):
    parts = str(leaf).split('.')
    return 'landed' in parts or any(
        part in LANDED and {'totals', 'allocations'} & set(parts[:i]) for i, part in enumerate(parts))


def the_releases(name):
    """True for a set the release wrote: one it named, or the narrowed copy it made of one."""
    base, found, lacks = name.partition('_less_')
    return base in RELEASE_SETS and (not found or all(kind in KINDS for kind in lacks.split('_')))


def _pointers(block):
    return {p[1:] for kind in ('view', 'edit') for p in (block.get(kind) if isinstance(block.get(kind), list) else [])
            if isinstance(p, str) and p.startswith('@')}


def without_landed(model, access):
    """``(access, notes)``: a stored access dict without the landed costs in the release's own sets for
    the outside roles, and a line for each role that lost them or whose list was left alone."""
    roles, sets = access.get('roles'), access.get('sets') or {}
    if model in BUYING or not isinstance(roles, dict):
        return access, []
    roles = {role: dict(block) if isinstance(block, dict) else block for role, block in roles.items()}
    sets, notes = dict(sets), []
    for name in sorted(sets):
        landed = [m for m in sets[name] if is_landed(m)] if isinstance(sets[name], list) else []
        using = [role for role, block in roles.items() if isinstance(block, dict) and name in _pointers(block)]
        outside = [role for role in using if role in OUTSIDE]
        if not landed or not outside:
            continue
        if not the_releases(name):
            notes.append(f'{model}: {", ".join(sorted(outside))} still read {", ".join(landed)} through the '
                         f"company's own set @{name}, left as the company wrote it")
            continue
        kept = [m for m in sets[name] if m not in landed]
        if len(outside) == len(using):
            sets[name] = kept
        else:
            base, _, lacks = name.partition('_less_')
            copy = f'{base}_less_' + '_'.join(k for k in KINDS if k == 'cost' or k in lacks.split('_'))
            sets[copy] = [m for m in sets.get(copy, kept) if not is_landed(m)]
            for role in outside:
                for kind in ('view', 'edit'):
                    if isinstance(roles[role].get(kind), list):
                        roles[role][kind] = [f'@{copy}' if p == f'@{name}' else p for p in roles[role][kind]]
        notes.append(f'{model}: {", ".join(sorted(outside))} no longer read {", ".join(landed)}')
    for role in OUTSIDE:
        block = roles.get(role)
        named = [p for kind in ('view', 'edit') for p in (block.get(kind) or []) if is_landed(p)] if isinstance(block, dict) else []
        if named:
            notes.append(f'{model}: {role} still reads {", ".join(dict.fromkeys(named))}, named on its own list, '
                         'left as the company wrote it')
    return ({**access, 'roles': roles, 'sets': sets} if sets != (access.get('sets') or {}) else access), notes


def forward(apps, schema_editor):
    from apps.core.services.access import clear_cache
    Setting = apps.get_model('core', 'Setting')
    for s in Setting.objects.filter(purpose='wc:model', parent_model__gt='').order_by('parent_model', 'pk'):
        held = s.config.get('access') if isinstance(s.config, dict) else None
        if not isinstance(held, dict):
            continue
        access, notes = without_landed(s.parent_model, held)
        for note in notes:
            print(f'  core.0116 {note}')
        if access != held:
            Setting.objects.filter(pk=s.pk).update(config={**s.config, 'access': access})
    clear_cache()


class Migration(migrations.Migration):
    dependencies = [('core', '0114_portal_reads_their_amounts')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
