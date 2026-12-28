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


def test_a_state_with_no_sales_tax_is_charged_none_not_the_companys_rate():
    """L2p-008; Bill, Q810: "yes, no tax"."""
    from apps.accounts.management.commands.seed_tax_jurisdictions import US_STATES
    from apps.core.models import Setting
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    from apps.orgs.models import Customer
    from apps.transactions.services.pricing.tax_resolve import NO_SALES_TAX
    assert NO_SALES_TAX == {code for code, _name, rate, _ship in US_STATES if rate == 0}
    TaxJurisdiction.objects.filter(tax_jurisdiction__in=['US_OR', 'US_WY']).delete()
    home = TaxJurisdiction.objects.create(tax_jurisdiction='Home', tax_rate_sales=8, tax_rate_on_shipping=8, is_active=True)
    TaxJurisdiction.objects.create(tax_jurisdiction='US_OR', tax_rate_sales=0, is_active=False)      # as seeded
    profile = Setting.objects.get(purpose='wc:company_profile')
    profile.config = {**profile.config, 'tax': {**(profile.config.get('tax') or {}), 'default_jurisdiction_id': home.pk}}
    profile.save()

    def taxed(zip_code, **more):
        buyer = Customer.objects.create(company='Ann', addresses={'ship_to': {'full_address': f'1 Main St {zip_code}'}}, **more)
        order = save_record(Actor.system(), {'customer': buyer.pk, 'lines': [{'quantity': {'active': 1}, 'price': {'unit': 100}}]},
                            model_key='order').obj
        order.refresh_from_db()
        return order.finance['sales_tax_rate'], order.finance['tax_on_shipping_rate'], order.totals['tax']
    assert taxed('97201') == (0, 0, 0)                                     # Portland, Oregon
    assert taxed('82001') == (8, 8, 8.0)                                   # Wyoming has no row here: the company's
    borough = TaxJurisdiction.objects.create(tax_jurisdiction='Juneau', tax_rate_sales=5, is_active=True)
    assert taxed('99801', tax_jurisdiction_id=borough.pk)[0] == 5          # named on the customer: it is charged
