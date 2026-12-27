"""A customer and a buyer read the amounts on their own orders, quotes and invoices.

The lists a new installation was given named no totals leaf, so the console could show neither what
an invoice came to nor what was owed on it. This adds the leaves access.PORTAL_TOTALS names to the
stored role lists the release itself wrote: the seeded list, word for word, or '@customer_view' whose
set gives the document's total. They go on the role's own list; no set is changed. Any other list,
one that points at a set the company named included, is the company's: it is left alone, and printed.
No cost, margin or commission leaf is among them. Safe to run again. The reverse does nothing.
Frozen: the leaves and the lists are literals here.
"""
from django.db import migrations

AMOUNTS = ['totals.amount', 'totals.discount', 'totals.taxable', 'totals.tax', 'totals.shipping', 'totals.other',
           'totals.finance_charge', 'totals.total', 'totals.received', 'totals.paid', 'totals.adjusted',
           'totals.balance', 'totals.cash_state']
IDENTITY = ['id', 'ida', 'status', 'dt_created']
SEEDED = {
    'invoice': IDENTITY,
    'quote': IDENTITY,
    'order': [*IDENTITY, 'attention', 'dt_needed', 'ship_via', 'purpose', 'lines.item.item_id', 'lines.quantity.active'],
}
ROLES = ('customer', 'buyer')


def with_the_amounts(model, access):
    """``(access, notes)``: a stored access dict with the amounts on the customer's and buyer's lists
    the release wrote, and a line for each list that changed or was left alone."""
    roles, sets = access.get('roles'), access.get('sets') or {}
    if not isinstance(roles, dict):
        return access, []
    changed, notes = {}, []
    for role in ROLES:
        block = roles.get(role)
        view = block.get('view') if isinstance(block, dict) else None
        if not isinstance(view, list):
            continue
        reached = [leaf for p in view for leaf in ((sets.get(p[1:]) or []) if str(p).startswith('@') else [p])]
        missing = [leaf for leaf in AMOUNTS if leaf not in reached]
        if not missing:
            continue
        named = [p for p in view if p not in AMOUNTS]
        ours = set(named) == set(SEEDED[model]) or (named == ['@customer_view'] and 'totals.total' in reached)
        if not ours:
            notes.append(f'{model}: {role} view list left as the company wrote it, without {", ".join(missing)}')
            continue
        changed[role] = {**block, 'view': [*view, *missing]}
        notes.append(f'{model}: {role} now views {", ".join(missing)}')
    return ({**access, 'roles': {**roles, **changed}} if changed else access), notes


def forward(apps, schema_editor):
    from apps.core.services.access import clear_cache
    Setting = apps.get_model('core', 'Setting')
    for s in Setting.objects.filter(purpose='wc:model', parent_model__in=list(SEEDED)).order_by('parent_model', 'pk'):
        held = s.config.get('access') if isinstance(s.config, dict) else None
        if not isinstance(held, dict):
            continue
        access, notes = with_the_amounts(s.parent_model, held)
        for note in notes:
            print(f'  core.0116 {note}')
        if access != held:
            Setting.objects.filter(pk=s.pk).update(config={**s.config, 'access': access})
    clear_cache()


class Migration(migrations.Migration):
    dependencies = [('core', '0115_packages_have_their_own_record')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
