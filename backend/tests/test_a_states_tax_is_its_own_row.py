"""A state's rate comes from the state's own jurisdiction, US_XX, never from one whose name holds its two
letters (L2p-007)."""
import pytest

from apps.accounts.models import TaxJurisdiction
from apps.transactions.services.pricing.tax_resolve import _lookup_from_jurisdiction

pytestmark = pytest.mark.django_db


def test_a_county_is_not_a_state():
    TaxJurisdiction.objects.filter(tax_jurisdiction__in=['US_OR', 'US_CO']).delete()
    TaxJurisdiction.objects.create(tax_jurisdiction='Orange County', tax_rate_sales=7.75, is_active=True)
    assert _lookup_from_jurisdiction(state='OR') is None and _lookup_from_jurisdiction(state='CO') is None
    colorado = TaxJurisdiction.objects.create(tax_jurisdiction='US_CO', tax_rate_sales=2.9, is_active=True)
    assert _lookup_from_jurisdiction(state='co')['id'] == colorado.pk
    assert _lookup_from_jurisdiction(jurisdiction_name='orange county')['sales_rate'] == 7.75
