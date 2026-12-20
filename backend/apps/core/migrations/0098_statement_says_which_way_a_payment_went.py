"""The stored Statement says which way each payment went, and what the sign of the unapplied total means
to the customer reading it (Bill, 2026-12-20: "state the total of unapplied payments. Payments can be
negative, that we paid them money that is not in balance with their account").

The table's first column now prints "Payment received" or "Paid to customer", so it is wider; the words
come from aged_receivables. A label or width a company has changed keeps its own.
"""
import copy

from django.db import migrations

LABEL = 'Unapplied Payments (- is in your favor)'
WIDTHS = {'type': ('8%', '20%'), 'number': ('18%', '14%'), 'date': ('14%', '12%'), 'due': ('14%', '12%')}


def says_which_way(config):
    """A Statement's config with the label and the widths; any other report's as it was."""
    sections = ((config or {}).get('form') or {}).get('sections') or []
    if not any(row.get('field') == 'statement.credits' for s in sections if s.get('type') == 'totals'
               for row in s.get('rows') or []):
        return config
    config = copy.deepcopy(config)
    for section in config['form']['sections']:
        if section.get('type') == 'totals':
            for row in section['rows']:
                if (row.get('field'), row.get('label')) == ('statement.credits', 'Unapplied Payments'):
                    row['label'] = LABEL
        elif section.get('type') == 'data_table':
            columns = [c for c in section['columns'] if c.get('field') in WIDTHS]
            if all(c.get('width') == WIDTHS[c['field']][0] for c in columns):
                for column in columns:
                    column['width'] = WIDTHS[column['field']][1]
    return config


def forward(apps, schema_editor):
    Report = apps.get_model('core', 'Report')
    for report in Report.objects.filter(target_model='customer'):
        config = says_which_way(report.config)
        if config != report.config:
            Report.objects.filter(pk=report.pk).update(config=config)


class Migration(migrations.Migration):

    dependencies = [('core', '0097_aging_report_shows_unapplied')]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
