"""An installation that is running shows Inventory Adjustment in the side menu (Bill, Q847; browser pass 2026-12-30,
defect 11). A person who never saved a side menu is given the default, which now lists it
(services/ui_config.DEFAULT_UI_CONFIG). A person who did save one has it on their own Contact, config.ui.navbar.dashboards,
and that list wins: this adds the one entry to the end of it and changes nothing else of theirs. Employees only: a
portal person's menu is fixed, and a rep makes no workorder.

Running it twice adds it once. A person who takes it off afterwards keeps it off. Going back does nothing.
Frozen: the entry and the roles are literals here.
"""
from django.db import migrations

ENTRY = 'adjust'
EMPLOYEES = ('admin', 'accounting', 'sales', 'production', 'warehouse', 'support')


def forward(apps, schema_editor):
    Contact = apps.get_model('core', 'Contact')
    from django.db.models import Q
    added = 0
    people = Contact.objects.filter(Q(role__in=EMPLOYEES) | Q(is_superuser=True), config__ui__navbar__has_key='dashboards')
    for person in people.only('id', 'config').iterator():
        config = person.config
        menu = config['ui']['navbar']['dashboards']
        if not isinstance(menu, list) or ENTRY in menu:
            continue
        menu.append(ENTRY)
        Contact.objects.filter(pk=person.pk).update(config=config)      # theirs: no version, no dt_modified moved
        added += 1
    if added:
        print(f"  core.0131 Inventory Adjustment added to {added} saved side menu(s)")


class Migration(migrations.Migration):
    dependencies = [('core', '0130_balance_check_for_an_installation')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
