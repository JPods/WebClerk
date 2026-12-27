"""The admin tools that write Settings, or make and delete sample records, are assigned to the superuser.

The release assigned them to admin. This changes the role on the tool's own Report where it still says
admin, and prints each one; a tool given to any other role is the company's choice and is left. Safe to
run again. The reverse does nothing. Frozen: the commands are literals here.
"""
from django.db import migrations

COMMANDS = ('seed_model_definitions', 'seed_company_settings', 'load_demo_data', 'remove_demo_data', 'seed_demo')


def forward(apps, schema_editor):
    Report = apps.get_model('core', 'Report')
    for tool in Report.objects.filter(target_model='setting', category='utility', config__command__in=COMMANDS,
                                      role_required__iexact='admin').order_by('pk'):
        Report.objects.filter(pk=tool.pk).update(role_required='superuser')
        print(f'  core.0117 {tool.name} ({tool.config["command"]}): admin -> superuser')


class Migration(migrations.Migration):
    dependencies = [('core', '0116_landed_costs_stay_inside')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
