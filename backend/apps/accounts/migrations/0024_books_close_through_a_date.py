"""The books close through a date, not by the month (Bill, 2026-12-20: "In JPods construction companies
their accounting period is 1 week").

- The company profile gets ``accounting.period``, how long a period usually is: a month. One that says
  already is left.
- A close kept the old way (Document target_model ``eom_close``, config.period YYYY-MM) becomes a close
  through the last day of its month. It keeps the moments it closed, a UTC month. Of several closes of
  one month the last stands; the others are superseded; a reopened one stays reopened.
- The mark on a document (metadata.eom.period_locked, YYYY-MM) becomes metadata.period_close.end_date.

Backwards does nothing: the old code reads no date, and no money changed.
"""
import calendar
from datetime import datetime, timezone

from django.db import migrations

PERIOD = {'length': 'month', 'week_ends': 'sunday'}
MARKED = ('Invoice', 'Cash', 'Receipt', 'WorkOrder', 'Purchase')


def _month(period):
    """(end_date, first moment, last moment) of 'YYYY-MM' as the old close had it: a UTC month."""
    year, month = (int(part) for part in period.split('-'))
    first = int(datetime(year, month, 1, tzinfo=timezone.utc).timestamp() * 1000)
    days = calendar.monthrange(year, month)[1]
    return f'{year}-{month:02d}-{days:02d}', first, first + days * 86_400_000 - 1


def forward(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for company in Setting.objects.filter(purpose='wc:company_profile'):
        config = company.config if isinstance(company.config, dict) else {}
        accounting = config.get('accounting') or {}
        if not accounting.get('period'):
            Setting.objects.filter(pk=company.pk).update(
                config={**config, 'accounting': {**accounting, 'period': PERIOD}})

    Document = apps.get_model('docs', 'Document')
    standing = set()
    for close in Document.objects.filter(target_model='eom_close').order_by('-dt_created', '-pk'):
        config = close.config or {}
        end_date, first, last = _month(config['period'])
        status = 'reopened' if config.get('reopened') and end_date not in standing else (
            'superseded' if end_date in standing else 'active')
        standing.add(end_date)
        Document.objects.filter(pk=close.pk).update(target_model='period_close', status=status, config={
            **config, 'start_date': end_date[:8] + '01', 'end_date': end_date, 'dt_start': first, 'dt_through': last})

    for name in MARKED:
        Model = apps.get_model('transactions', name)
        for pk, metadata in Model.objects.filter(metadata__has_key='eom').values_list('pk', 'metadata'):
            eom = metadata.pop('eom') or {}
            if eom.get('period_locked'):
                metadata['period_close'] = {'end_date': _month(eom['period_locked'])[0],
                                            'dt_marked': eom.get('dt_period_locked')}
            Model.objects.filter(pk=pk).update(metadata=metadata)


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0023_value_hyphens_choices'),
        ('core', '0099_alice_log_names_the_money'),
        ('docs', '0011_share_link'),
        ('transactions', '0070_cash_categories_that_are_no_expense'),
    ]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
