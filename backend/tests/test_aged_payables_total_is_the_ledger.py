"""The aged payables report totals the whole payables ledger (L2b-024)."""
from datetime import date
from decimal import Decimal

import pytest
from django.db.models import Sum

from apps.accounts.models import Ledger
from apps.accounts.services.aged_payables import NO_PAYEE, aged_payables_report
from apps.orgs.models import Vendor

pytestmark = pytest.mark.django_db


def _payable(n, value, **payee):
    return Ledger.objects.create(model_name='receipt', parent_id=900_000 + n, source='AP', ida=f'P-{n}',
                                 value_original=Decimal(value), value_available=Decimal(value), **payee)


def test_every_open_payable_is_on_the_report():
    mill = Vendor.objects.create(company='Mill')
    _payable(1, '100', org_id=mill.pk)
    _payable(2, '30')                                  # names no payee
    even = Vendor.objects.create(company='Even')
    _payable(4, '12', org_id=even.pk), _payable(5, '-12', org_id=even.pk)   # a bill and a credit to settle

    report = aged_payables_report(date(2026, 12, 28))

    assert report['grand_totals']['balance_due'] == 130.0 == float(
        Ledger.objects.filter(source='AP').aggregate(s=Sum('value_available'))['s'])
    rows = [(v['id'], v['name'], v['balance_due'], len(v['lines'])) for v in report['vendors']]
    assert rows == [(even.pk, 'Even', 0.0, 2), (mill.pk, 'Mill', 100.0, 1),
                    (None, NO_PAYEE, 30.0, 1)]
    assert aged_payables_report(date(2026, 12, 28), vendor_ids=[])['vendors'] == []
