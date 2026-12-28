"""A manufacturer's rebate is accrued once for each purchase, whatever period is run and however often (L2c-034)."""
from decimal import Decimal

import pytest

from apps.accounts.models import GlJournal
from apps.accounts.services.chart import role_account
from apps.orgs.models import OrgBase
from apps.orgs.services.rebate_accrual import accrue_manufacturer_rebate
from apps.transactions.models import Purchase

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]


@pytest.fixture
def maker():
    return OrgBase.objects.create(company='Maker', org_type='manufacturer', is_active=True, prefs={'rebate_rate_pct': 5})


def _purchase(maker, total):
    purchase = Purchase.objects.create(manufacturer_id=maker.pk)
    Purchase.objects.filter(pk=purchase.pk).update(totals={'total': total})
    return purchase


def _income(maker):
    rows = GlJournal.objects.filter(source='rebate', source_id=maker.pk, account=role_account('other_income'))
    return round(sum((r.credit or 0) - (r.debit or 0) for r in rows), 2)


def _rebates(maker):
    maker.refresh_from_db()
    return maker.financial['manufacturer']['rebates']


def test_a_second_run_posts_nothing(maker):
    _purchase(maker, 1000); _purchase(maker, 200)
    assert accrue_manufacturer_rebate(maker.pk)['rebate_earned'] == '60.00'
    again = accrue_manufacturer_rebate(maker.pk)
    assert (again['rebate_earned'], again['already_accrued']) == ('0', 2)
    assert _income(maker) == 60 and Decimal(str(_rebates(maker)['earned_ytd'])) == 60


def test_a_later_purchase_is_accrued_alone(maker):
    _purchase(maker, 1000)
    accrue_manufacturer_rebate(maker.pk)
    _purchase(maker, 300)
    assert accrue_manufacturer_rebate(maker.pk)['rebate_earned'] == '15.00'
    _purchase(maker, -100)                                        # goods sent back lower it
    accrue_manufacturer_rebate(maker.pk)
    assert _income(maker) == 60 and Decimal(str(_rebates(maker)['pending'])) == 60


def test_an_earlier_accrual_that_names_no_purchase_is_not_guessed_at(maker):
    _purchase(maker, 1000)
    row = GlJournal.objects.create(account=role_account('other_income'), credit=50, source='rebate', type='accrual',
                                   source_model='orgbase', source_id=maker.pk)
    done = accrue_manufacturer_rebate(maker.pk)
    assert (done['rebate_earned'], done['not_known']) == ('0', 1) and _income(maker) == 50
    later = _purchase(maker, 200)
    Purchase.objects.filter(pk=later.pk).update(dt_created=row.dt_created + 1)
    done = accrue_manufacturer_rebate(maker.pk, period_end_ms=row.dt_created + 10)
    assert (done['rebate_earned'], done['not_known']) == ('10.00', 1)


def test_a_missing_account_leaves_no_half_of_it(maker, monkeypatch):
    from apps.accounts.services import chart
    _purchase(maker, 1000)

    def missing(role, **kwargs):
        raise ValueError('no account')
    monkeypatch.setattr(chart, 'role_account', missing)
    with pytest.raises(ValueError):
        accrue_manufacturer_rebate(maker.pk)
    maker.refresh_from_db()
    assert not ((maker.financial or {}).get('manufacturer') or {}).get('rebates', {}).get('earned_ytd')
