"""Who works with payment records (Bill, 2026-12-28, Q822): "production and warehouse, read only"; "accounting, sales and
support read and write payment records". This replaces core 0080 on Cash alone, which let all five edit and create it.

A role's block on an installed Cash definition is changed only where it is still, word for word, what 0080 wrote and the
bundles shipped. Anything else is the company's own: it is left, and named in the output for the owner to look at. A
second run finds nothing to change. Frozen: the blocks are literals here. Backwards nothing goes.
"""
from django.db import migrations

WRITES = {'view': ['@all'], 'edit': ['@all'], 'scope': {}, 'create': True, 'delete': False, 'edit_scope': {}}
READS = {**WRITES, 'edit': [], 'create': False}
RULED = {'accounting': WRITES, 'sales': WRITES, 'support': WRITES, 'production': READS, 'warehouse': READS}
SHIPPED = WRITES                                             # what every one of the five had


def forward(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for setting in Setting.objects.filter(purpose='wc:model', parent_model='cash').order_by('pk'):
        access = setting.config.get('access') if isinstance(setting.config, dict) else None
        roles = access.get('roles') if isinstance(access, dict) else None
        if not isinstance(roles, dict):
            continue
        # The two scopes may be unwritten: that is the same as empty.
        held = {role: {'scope': {}, 'edit_scope': {}, **block} if isinstance(block, dict) else block
                for role, block in ((r, roles.get(r)) for r in RULED)}
        changed = [role for role, block in held.items() if block == SHIPPED != RULED[role]]
        own = [role for role, block in held.items() if block not in (SHIPPED, RULED[role])]
        if changed:
            roles = {**roles, **{role: dict(RULED[role]) for role in changed}}
            Setting.objects.filter(pk=setting.pk).update(
                config={**setting.config, 'access': {**access, 'roles': roles}})
            print(f'  transactions.0087: Cash definition {setting.pk}: {" and ".join(changed)} now read payment records only')
        if own:
            print(f'  transactions.0087: Cash definition {setting.pk}: left as this company has it: {", ".join(own)}. '
                  f'The rule is that production and warehouse read, and accounting, sales and support read and write.')


class Migration(migrations.Migration):

    dependencies = [('transactions', '0086_a_refund_says_its_surcharge_part')]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
