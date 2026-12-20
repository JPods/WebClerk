"""The stored Statement prints what the customer owes, and no screen names config.ship_to
(Bill's lead, 2026-12-20).

A Statement's table named an invoice's fields but was handed the customer, so it printed no rows; its
figures came from a stored summary that leaves out what is not due yet. It names the statement the
server ages (aged_receivables.customer_statement), put on the customer as it prints. The past-due
notices asked for aging.past_61 and the like, which nothing carries: there is one for each age group,
by the days the oldest open invoice is late, and each is held until Bill answers Q412.

The server drew a second customer statement; its report is switched off and the browser's is the one.

A requisition has no ship-to (its purchase does), so its form loses the column that could never fill.
The seeds and bundles say the same; tests/test_statement_prints.py holds them together.
"""
import copy

from django.db import migrations

MONEY = {'format': 'currency'}
COLUMNS = [
    {'field': 'type', 'label': 'Type', 'align': 'left', 'width': '8%'},
    {'field': 'number', 'label': 'Number', 'align': 'left', 'width': '18%'},
    {'field': 'date', 'label': 'Date', 'align': 'left', 'format': 'date', 'width': '14%'},
    {'field': 'due', 'label': 'Due', 'align': 'left', 'format': 'date', 'width': '14%'},
    {'field': 'original', 'label': 'Amount', 'align': 'right', **MONEY},
    {'field': 'balance', 'label': 'Balance', 'align': 'right', **MONEY},
]
ROWS = [
    {'field': 'statement.future', 'label': 'Due after 30 Days', **MONEY},
    {'field': 'statement.current', 'label': 'Due within 30 Days', **MONEY},
    {'field': 'statement.period_1', 'label': '1-30 Days', **MONEY},
    {'field': 'statement.period_2', 'label': '31-60 Days', **MONEY},
    {'field': 'statement.period_3', 'label': '61+ Days', **MONEY},
    {'field': 'statement.credits', 'label': 'Unapplied Payments', **MONEY},
    {'field': 'statement.balance_due', 'label': 'Total Due', 'bold': True, **MONEY},
]
#: One notice an age group, the oldest first. `held` keeps a rule from printing: take it off when Bill
#: has answered Q412 on the wording.
NOTICES = [
    {'when': 'statement.days_past_due > 90', 'held': True, 'style': 'bold',
     'text': 'FINAL NOTICE: Your account is over 90 days past due. '
             'Immediate payment is required to avoid collection action.'},
    {'when': 'statement.days_past_due > 60', 'held': True,
     'text': 'Your account is over 60 days past due. Please contact us immediately to arrange payment.'},
    {'when': 'statement.days_past_due > 30', 'held': True,
     'text': 'Your account is over 30 days past due. Please remit payment now.'},
    {'when': 'statement.days_past_due > 0', 'held': True,
     'text': 'Your account is past due. Please remit payment at your earliest convenience.'},
]


def restate(config):
    """A customer report's config, its one-customer statement naming what it is given."""
    sections = ((config or {}).get('form') or {}).get('sections') or []
    kinds = {s.get('type') for s in sections}
    if not kinds:
        return config
    config = copy.deepcopy(config)
    if not {'address_blocks', 'data_table'} <= kinds:
        for section in config['form']['sections']:              # a list of customers: the Aging Report
            for column in section.get('columns') or []:
                if (column.get('field'), column.get('label')) == ('financial.customer.aging.future', 'Current'):
                    column['field'] = 'financial.customer.balances.current'    # due soon is current too
        return config
    for section in config['form']['sections']:
        if section['type'] == 'data_table' and any(c.get('field') == 'totals.balance' for c in section['columns']):
            section['columns'] = copy.deepcopy(COLUMNS)
        elif section['type'] == 'totals' and any(
                str(r.get('field', '')).startswith('financial.customer.aging.') for r in section['rows']):
            section['rows'] = copy.deepcopy(ROWS)
        elif section['type'] == 'address_blocks':
            for field in [f for column in section['columns'] for f in column['fields']]:
                if field.get('field') == 'financial.customer.balances.due':
                    field['field'] = 'statement.balance_due'
    rules = (config.get('statement') or {}).get('comments') or []
    if any(str(r.get('when', '')).startswith('aging.') for r in rules):
        config['statement']['comments'] = copy.deepcopy(NOTICES) + [
            r for r in rules if not str(r.get('when', '')).startswith('aging.')]
    return config


def without_ship_to(config):
    """A model definition whose screens name no config.ship_to; a column left empty goes with it."""
    layout = (config or {}).get('layout')
    if 'config.ship_to.' not in str(layout):
        return config

    def kept(node):
        if isinstance(node, list):
            return [kept(n) for n in node if not (isinstance(n, dict) and _gone(n))]
        return {k: kept(v) for k, v in node.items()} if isinstance(node, dict) else node

    return {**config, 'layout': kept(layout)}


def _gone(node):
    if str(node.get('field', '')).startswith('config.ship_to.'):
        return True
    fields = node.get('fields')
    return bool(fields) and all(isinstance(f, dict) and _gone(f) for f in fields)


def drawn_by_the_server(config):
    """The server's own customer statement: it aged by another date and left unapplied payments out."""
    return (config or {}).get('template') == 'customer_statement' and not config.get('form')


def forward(apps, schema_editor):
    Report = apps.get_model('core', 'Report')
    for report in Report.objects.filter(target_model='customer', is_active=True):
        if drawn_by_the_server(report.config):
            Report.objects.filter(pk=report.pk).update(is_active=False)      # the Statement report is the one
    for rows, change in ((apps.get_model('core', 'Report').objects.filter(target_model='customer'), restate),
                         (apps.get_model('core', 'Setting').objects.filter(purpose='wc:model'), without_ship_to)):
        for row in rows:
            config = change(row.config)
            if config != row.config:
                type(row).objects.filter(pk=row.pk).update(config=config)


class Migration(migrations.Migration):

    dependencies = [('core', '0094_print_forms_name_served_fields')]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
