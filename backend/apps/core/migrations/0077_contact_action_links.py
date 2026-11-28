from django.db import migrations


# A contact's refs.links names each kind of link as its own leaf, and `action` was not among
# them: the two-sided link writer stored a contact's actions there all the same, but no role's
# list named the leaf, so the next-action column was never served (2026-11-28). Every list of
# the contact definition that names refs.links.address now names refs.links.action before it.

def with_action_links(node):
    if isinstance(node, dict):
        return {k: with_action_links(v) for k, v in node.items()}
    if not isinstance(node, list):
        return node
    out = [with_action_links(v) for v in node]
    if 'refs.links.address' in out and 'refs.links.action' not in out:
        at = out.index('refs.links.address')
        return out[:at] + ['refs.links.action'] + out[at:]
    return out


def name_it_in_the_definition(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for setting in Setting.objects.filter(purpose='wc:model', parent_model='contact'):
        config = with_action_links(setting.config or {})
        if config != setting.config:
            Setting.objects.filter(pk=setting.pk).update(config=config)


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0076_role_employee_becomes_support'),
    ]

    operations = [
        migrations.RunPython(name_it_in_the_definition, migrations.RunPython.noop),
    ]
