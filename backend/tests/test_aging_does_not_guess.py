"""Aging reads the org's ledger rows by the company's day, and a GL preview that cannot be written fails the save
(L2b-026, L2b-027)."""
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from django.db import DatabaseError

from apps.accounts.models import Ledger
from apps.accounts.services import aging, ledger_balance
from apps.accounts.services.aged_receivables import aged_receivables_report
from apps.core.models import Setting
from apps.orgs.models import Customer
from apps.transactions.models import Cash, Invoice

pytestmark = pytest.mark.django_db


def test_a_row_that_only_mentions_the_org_is_not_its_balance():
    ann, bob = (Customer.objects.create(company=name) for name in ('Ann', 'Bob'))
    Ledger.objects.create(model_name='invoice', parent_id=900_001, source='AR', ida='L-1', org_id=bob.pk,
                          value_original=Decimal('40'), value_available=Decimal('40'),
                          refs={'links': {'org': {'id': ann.pk}}})
    assert ledger_balance.calculate_aging_buckets(ann.pk)['total'] == 0
    assert ledger_balance.calculate_aging_buckets(bob.pk)['total'] == Decimal('40')


def test_today_is_the_companys_day(monkeypatch):
    """20:00 on the 27th in Chicago is the 28th in London: a bill due the 27th is not late."""
    from zoneinfo import ZoneInfo

    from django.utils import timezone as clock
    from apps.transactions.services import time_sheet
    monkeypatch.setattr(clock, 'now', lambda: datetime(2026, 12, 28, 2, 0, tzinfo=timezone.utc))
    monkeypatch.setattr(time_sheet, 'company_zone', lambda: ZoneInfo('America/Chicago'))
    assert aging.company_today() == date(2026, 12, 27)
    company = Setting.objects.get(purpose='wc:company_profile')
    Setting.objects.filter(pk=company.pk).update(config={**company.config, 'receivables': {
        'finance_charge_pct': 1.5, 'finance_charge_grace_days': 10, 'finance_charge_minimum': 1,
        'finance_charge_term': 'DOR'}})
    assert aged_receivables_report()['as_of_date'] == '2026-12-27'


@pytest.mark.parametrize('model', [Invoice, Cash])
def test_a_gl_preview_that_cannot_be_written_is_not_passed_over(model, monkeypatch):
    from django.db.models import QuerySet
    record = model.objects.create()
    write = QuerySet.update

    def fails(self, **values):
        if 'metadata' in values:
            raise DatabaseError('disk full')
        return write(self, **values)
    monkeypatch.setattr(QuerySet, 'update', fails)
    stage = {Invoice: ledger_balance._stage_invoice_gl_accounts, Cash: ledger_balance._stage_cash_gl_accounts}[model]
    with pytest.raises(DatabaseError):
        stage(record)
