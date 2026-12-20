"""The stored Aging Report shows each customer's unapplied payments, and the net after them (Bill,
2026-12-20: "a flag to apply the payment or correct the payment data").

Its rows become the aged receivables report's own customers (UniversalPrint.withAging), so its net is that
report's total. Payments are listed under their customer, and invoices that name no customer on that line; they have no age and stay out of the age groups.
A report a company has given other columns keeps them as they are: these rows do not carry them.
"""
import copy

from django.db import migrations

MONEY = {'align': 'right', 'format': 'currency'}
SERVED = {
    'financial.customer.balances.current': 'not_due',
    'financial.customer.aging.period_1': 'aging.period_1',
    'financial.customer.aging.period_2': 'aging.period_2',
    'financial.customer.aging.period_3': 'aging.period_3',
    'financial.customer.balances.due': 'aged',
}
SAME = {'ida', 'company', 'attention_rep'}
UNAPPLIED = [{'field': 'aging.credits', 'label': 'Unapplied', 'flag': 'payments', **MONEY},
             {'field': 'balance_due', 'label': 'Net', **MONEY}]
DETAIL = {'source': 'to_correct', 'label': 'To apply or correct', 'fields': [
    {'field': 'type'}, {'field': 'number'}, {'field': 'date', 'format': 'date'},
    {'field': 'original', 'label': 'Amount', 'format': 'currency'},
    {'field': 'balance', 'label': 'Remaining', 'format': 'currency'}]}


def with_unapplied(config):
    """A customer report's config, its table of aged customers naming the unapplied payments too."""
    sections = ((config or {}).get('form') or {}).get('sections') or []
    tables = [s for s in sections if s.get('type') == 'data_table']
    if len(tables) != 1 or any(s.get('type') == 'address_blocks' for s in sections):
        return config
    names = {c.get('field') for c in tables[0].get('columns') or []}
    if 'financial.customer.balances.due' not in names or names - SAME - set(SERVED) \
            or tables[0].get('group_by') not in {None, '', *SAME}:
        return config
    config = copy.deepcopy(config)
    for section in config['form']['sections']:
        if section['type'] == 'data_table':
            columns = []
            for column in section['columns']:
                total = column['field'] == 'financial.customer.balances.due'
                columns.append({**column, 'field': SERVED.get(column['field'], column['field']),
                                **({'label': 'Aged'} if total and column.get('label') == 'Total' else {})})
                if total:
                    columns += copy.deepcopy(UNAPPLIED)
            section.update(columns=columns, detail=copy.deepcopy(DETAIL))
        elif section['type'] == 'footer':
            for field in section.get('fields') or []:
                if field.get('field') == 'dt_created':        # a list has none: the date printed empty
                    field['field'] = 'as_of_date'
    return config


def forward(apps, schema_editor):
    Report = apps.get_model('core', 'Report')
    for report in Report.objects.filter(target_model='customer'):
        config = with_unapplied(report.config)
        if config != report.config:
            Report.objects.filter(pk=report.pk).update(config=config)


class Migration(migrations.Migration):

    dependencies = [('core', '0096_past_due_notices_print')]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
