"""The company's cost, margin and commission leave the view and edit lists of the roles that may
not view them (S2-001; Q562, Q571, Q628), and an agent loses its block on the ledger (L2c-022).

A customer's or buyer's list on order, invoice and quote named lines.cost.unit, totals.margin and
the commission leaves; a vendor's and a manufacturer's named margin and commission; a rep and an
agent viewed every leaf. The rule is access.without_company_figures, the same one the shipped
bundles were written with: employees keep what they have; a rep or an agent loses cost and margin;
every other role loses cost, margin and commission; on a buying document the cost is the vendor's
own price and stays. With a ledger block an agent read every customer's receivables.
"""
from django.db import migrations


def forward(apps, schema_editor):
    from apps.core.services.access import without_company_figures
    Setting = apps.get_model('core', 'Setting')
    for setting in Setting.objects.filter(purpose='wc:model').exclude(parent_model=''):
        config = setting.config if isinstance(setting.config, dict) else {}
        held = config.get('access')
        if not isinstance(held, dict):
            continue
        access, _removed = without_company_figures(setting.parent_model, held)
        if setting.parent_model == 'ledger':
            (access.get('roles') or {}).pop('agent', None)
        if access != held:
            Setting.objects.filter(pk=setting.pk).update(config={**config, 'access': access})


class Migration(migrations.Migration):

    dependencies = [('core', '0104_lists_drop_columns_no_record_carries')]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
