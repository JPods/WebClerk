"""A document takes its party's values when its customer or vendor is set (readme 106 rule 3;
Bill, 2026-11-07: "On assigning a customer, the quote reloads with that customer's values").
The org's values replace the defaulted fields, not only blanks; a field the same payload
carries is the person's; where the org has none, the company default stays. On the server:
transactions/services/party_fill.py; the client-side applyCustomerDefaults is gone."""
import pytest

from apps.core.models import Setting
from apps.core.services.door import Actor
from apps.core.services.new import new_record
from apps.core.services.save import save_record
from apps.orgs.models import Customer, Vendor
from apps.transactions.models import Purchase, Quote

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin(django_user_model):
    return django_user_model.objects.create_superuser(
        email='party@example.com', password=None, name_first='Par', name_last='Ty', username='')


@pytest.fixture
def company(model_defaults):
    """Each model's definition carries the shipped defaults (readme 106 A); N10 is a Term too."""
    from apps.accounts.models import Term
    Term.objects.get_or_create(ida='N10', defaults={'name': 'N10', 'is_active': True})
    return Setting.objects.get(purpose='wc:company_profile')


def _as(user):
    return Actor(user=user, kind='user', source='wcapi')


def _quote(admin):
    return Quote.objects.get(pk=new_record(_as(admin), 'quote', {}).obj_id)


def _pick(admin, doc, model_key, party, org, **more):
    save_record(_as(admin), {'id': doc.pk, 'version': doc.version, f'{party}_id': org.pk, **more}, model_key=model_key)
    doc.refresh_from_db()
    return doc


BILL = {'contact_id': None, 'company': 'Acme Corp', 'attention': 'Ann Acme',
        'full_address': '1 Main St, Tulsa, OK 74103', 'instructions': 'dock 3'}


def test_a_customer_gives_the_quote_its_blocks_terms_and_level(admin, company):
    acme = Customer.objects.create(company='Acme Corp', terms='N10', price_level='wholesale',
                                   addresses={'bill_to': BILL},
                                   emails={'bill_to': {'email': 'ap@acme.test'}},
                                   phones={'bill_to': {'number': '918-555-0100'}})
    q = _pick(admin, _quote(admin), 'quote', 'customer', acme)
    assert (q.terms, q.price_level, q.attention) == ('N10', 'wholesale', 'Ann Acme')
    assert q.addresses['bill_to'] == BILL
    assert q.addresses['ship_to'] == BILL, 'a ship-to is the bill-to until split'
    assert q.emails == {'bill_to': {'email': 'ap@acme.test'}, 'ship_to': {'email': 'ap@acme.test'}}
    assert q.phones['ship_to']['number'] == '918-555-0100'


def test_an_org_with_empty_blocks_gives_its_own_name_and_attention(admin, company):
    """Rubble Manufacturing on 2026-11-06: its bill_to block was empty, the card showed its
    company and attention — the fallback the client fill had, now the server's."""
    rubble = Customer.objects.create(company='Rubble Manufacturing', attention='Barney Rubble')
    q = _pick(admin, _quote(admin), 'quote', 'customer', rubble)
    assert q.addresses['bill_to']['company'] == 'Rubble Manufacturing'
    assert q.addresses['bill_to']['attention'] == 'Barney Rubble'
    assert (q.terms, q.price_level) == ('N30', 'retail'), "the company's where the org has none"


def test_the_next_customer_replaces_the_last_ones_values_not_only_blanks(admin, company):
    acme = Customer.objects.create(company='Acme Corp', terms='N10', price_level='wholesale', addresses={'bill_to': BILL})
    plain = Customer.objects.create(company='Plain Co')
    q = _pick(admin, _quote(admin), 'quote', 'customer', acme)
    q = _pick(admin, q, 'quote', 'customer', plain)
    assert (q.terms, q.price_level) == ('N30', 'retail')
    assert q.addresses['bill_to']['company'] == 'Plain Co'
    assert q.addresses['ship_to']['company'] == 'Plain Co'


def test_what_the_same_payload_carries_is_the_persons(admin, company):
    acme = Customer.objects.create(company='Acme Corp', terms='N10', price_level='wholesale', addresses={'bill_to': BILL})
    mine = {'bill_to': {**BILL, 'attention': 'My Contact'}}
    q = _pick(admin, _quote(admin), 'quote', 'customer', acme, terms='N30', addresses=mine)
    assert q.terms == 'N30' and q.price_level == 'wholesale'
    assert q.addresses['bill_to']['attention'] == 'My Contact'
    assert 'ship_to' not in q.addresses or not q.addresses['ship_to'].get('company')


def test_a_vendor_gives_a_purchase_its_terms_and_vendor_block_only(admin, company):
    seller = Vendor.objects.create(company='Parts Inc', terms='N10', addresses={'bill_to': {**BILL, 'company': 'Parts Inc'}})
    po = Purchase.objects.get(pk=new_record(_as(admin), 'purchase', {}).obj_id)
    po = _pick(admin, po, 'purchase', 'vendor', seller)
    assert po.terms == 'N10'
    assert po.addresses['vendor']['company'] == 'Parts Inc'
    assert (po.addresses.get('bill_to') or {}).get('company') != 'Parts Inc', "the bill-to is the company's own"
    assert (po.addresses.get('ship_to') or {}).get('company') != 'Parts Inc', "the ship-to is the company's own"


def test_an_exempt_customer_carries_no_sales_tax(admin, company):
    church = Customer.objects.create(company='First Church', tax_exempt_code='501c3')
    q = _pick(admin, _quote(admin), 'quote', 'customer', church)
    assert q.finance['sales_tax_rate'] == 0 and q.finance['sales_tax_name'] == 'Exempt'


def test_a_later_save_without_the_party_takes_nothing(admin, company):
    acme = Customer.objects.create(company='Acme Corp', terms='N10', addresses={'bill_to': BILL})
    q = _pick(admin, _quote(admin), 'quote', 'customer', acme)
    acme.terms = 'N30'; acme.save()
    save_record(_as(admin), {'id': q.pk, 'version': q.version, 'comments': {'public': 'later'}}, model_key='quote')
    q.refresh_from_db()
    assert q.terms == 'N10', 'the party fires on the pick, not on every save'


def test_a_ship_via_from_the_org_lands_in_the_lists_own_spelling(admin, company):
    """Riverside Supplies' config said 'USPS'; the quote list says 'usps'. A spelling the list
    lacks is not written: code writing an unlisted value is refused, and the fill is code."""
    from apps.core.services import select_lists
    select_lists.replace_list('quote', 'ship_via', [{'value': 'usps'}, {'value': 'ups'}], actor=_as(admin))
    loud = Customer.objects.create(company='Loud Co', config={'defaults': {'fields': {'ship_via': 'USPS'}}})
    assert loud.config['defaults']['fields']['ship_via'] == 'usps', "the org's save stores the lists' spelling"
    q = _pick(admin, _quote(admin), 'quote', 'customer', loud)
    assert q.ship_via == 'usps'
    plain = Customer.objects.create(company='Plain Co')
    q = _pick(admin, q, 'quote', 'customer', plain)
    assert q.ship_via == 'usps', 'where the org has none the value stays (rule 3)'


def test_an_orgs_own_defaults_hold_only_what_it_has_no_column_for(admin, company):
    """The lead, readme 106: a column describes the org and party_fill copies it; config.defaults.fields
    is for the document fields the org has no column for. Never a value in both."""
    from django.core.exceptions import ValidationError
    with pytest.raises(ValidationError, match='columns'):
        Customer.objects.create(company='Twice Co', config={'defaults': {'fields': {'terms': 'N10'}}})
    with pytest.raises(ValidationError, match='nothing else'):
        Customer.objects.create(company='Loose Co', config={'defaults': {'ship_via': 'ups'}})
    from importlib import import_module
    migrate_org_config = import_module('apps.orgs.migrations.0014_org_defaults_in_config').migrate_org_config
    assert migrate_org_config({'ship_via': 'USPS'}) == {'defaults': {'fields': {'ship_via': 'usps'}, 'formatting': {}}}
    assert migrate_org_config({'credit_limit': 5}) == {'credit_limit': 5}


def test_an_orgs_priority_and_days_reach_its_quote_over_the_models(admin, company):
    rush = Customer.objects.create(company='Rush Co', config={'defaults': {'fields': {'priority': 'urgent', 'dt_needed_days': 2}}})
    q = _quote(admin)
    born = q.dt_needed
    q = _pick(admin, q, 'quote', 'customer', rush)
    assert q.priority == 'urgent'
    assert q.dt_needed < born, 'two days out, not the model\'s fourteen'
    q = _pick(admin, q, 'quote', 'customer', rush, priority='low')
    assert q.priority == 'low', 'the payload wins'


def test_a_customers_source_name_reaches_the_quote(admin, company):
    """Readme 106 B: source_name on every org, copied to a document like terms."""
    from apps.support.services import campaigns          # the source_name list (Bill, 2026-11-28)
    campaigns.add('referral'), campaigns.add('website')
    fair = Customer.objects.create(company='Fair Co', source_name='Referral')
    q = _pick(admin, _quote(admin), 'quote', 'customer', fair)
    assert q.source_name == 'referral'


def test_an_orgs_defaults_are_served_to_a_role_that_may_see_it(admin, company):
    """The org's config schema names its defaults block (OrgDefaults), so the definition's leaves
    carry it and the projection serves it — before 2026-11-07 the leaf enumeration stopped at the
    loose config.ship_via and an org's block came back as {} (core 0073 grows the stored sets)."""
    from apps.core.models import Setting
    from apps.core.services import field_leaves
    from apps.core.services.access import default_access
    from apps.core.services.field_projection import filter_response_data
    from apps.core.services.record_serialize import to_dict
    leaves = field_leaves.model_leaves('customer')['leaves']
    assert {'source_name', 'config.defaults.fields.ship_via', 'config.defaults.formatting.currency'} <= set(leaves)
    assert 'config.ship_via' not in leaves
    setting = Setting.objects.get(purpose='wc:model', parent_model='customer')
    setting.config = {**setting.config, 'access': default_access('customer')}
    setting._setting_create_authorized = True
    setting.save()
    north = Customer.objects.create(company='North Co', config={'defaults': {'fields': {'ship_via': 'ups'}, 'formatting': {'currency': 'CAD'}}})
    served = filter_response_data(_as(admin), 'customer', to_dict(north))
    assert served['config']['defaults'] == {'fields': {'ship_via': 'ups'}, 'formatting': {'currency': 'CAD'}}


def test_a_role_with_all_writes_an_orgs_defaults_and_source_through_the_door(admin, company):
    """The write side of the leaf enumeration (the lead, after 9c48a00): a superuser saves an org's
    config.defaults.fields.ship_via and its source_name through save_record, and both are stored
    — before core 0073 the door dropped them as paths no list named."""
    from apps.core.models import Setting
    from apps.core.services import select_lists
    from apps.core.services.access import default_access
    setting = Setting.objects.get(purpose='wc:model', parent_model='customer')
    setting.config = {**setting.config, 'access': default_access('customer')}
    setting._setting_create_authorized = True
    setting.save()
    from apps.support.services import campaigns          # the source_name list (Bill, 2026-11-28)
    campaigns.add('referral'), campaigns.add('website')
    select_lists.replace_list('order', 'ship_via', [{'value': 'ups'}, {'value': 'usps'}], actor=_as(admin))
    west = Customer.objects.create(company='West Co')
    saved = save_record(_as(admin), {'id': west.pk, 'version': west.version, 'source_name': 'referral',
                                     'config': {'defaults': {'fields': {'ship_via': 'UPS'}}}}, model_key='customer')
    west.refresh_from_db()
    assert west.source_name == 'referral'
    assert west.config['defaults']['fields'] == {'ship_via': 'ups'}, "stored in the lists' spelling"
    assert saved.record['config']['defaults']['fields'] == {'ship_via': 'ups'} and saved.record['source_name'] == 'referral'


# ── the last customer's sales tax never stays (L2a-022) ───────────────

@pytest.fixture
def taxed(admin, company):
    """A quote carrying a customer's rate, with no company default jurisdiction to fall back on."""
    from apps.accounts.models.tax_jurisdiction import TaxJurisdiction
    company.config = {**company.config, 'tax': {**(company.config.get('tax') or {}), 'default_jurisdiction_id': 0}}
    company.save()
    place = TaxJurisdiction.objects.create(tax_jurisdiction='Taxville', tax_name='Taxville', tax_rate_sales=8.25,
                                           tax_rate_on_shipping=3, tax_rate_cost=2, is_active=True)
    payer = Customer.objects.create(company='Tax Payer', tax_jurisdiction_id=place.pk)
    q = _pick(admin, _quote(admin), 'quote', 'customer', payer)
    assert (q.finance['sales_tax_rate'], q.finance['sales_tax_id']) == (8.25, place.pk)
    return q


def test_a_customer_with_no_rate_clears_the_last_ones_and_the_person_is_told(admin, taxed):
    nowhere = Customer.objects.create(company='Nowhere Ltd', addresses={'bill_to': {
        **BILL, 'company': 'Nowhere Ltd', 'full_address': '1 High St, Leeds, England'}})
    result = save_record(_as(admin), {'id': taxed.pk, 'version': taxed.version, 'customer_id': nowhere.pk},
                         model_key='quote')
    taxed.refresh_from_db()
    assert {k: taxed.finance[k] for k in ('sales_tax_rate', 'sales_tax_name', 'sales_tax_id', 'cost_tax_rate',
                                          'tax_on_shipping_rate')} == {
        'sales_tax_rate': None, 'sales_tax_name': '', 'sales_tax_id': 0, 'cost_tax_rate': None,
        'tax_on_shipping_rate': None}
    assert any('No sales tax rate was found for Nowhere Ltd' in m for m in result.messages), result.messages


def test_an_exempt_customer_keeps_no_part_of_the_last_ones_tax(admin, taxed):
    church = Customer.objects.create(company='Second Church', tax_exempt_code='501c3')
    q = _pick(admin, taxed, 'quote', 'customer', church)
    assert (q.finance['sales_tax_rate'], q.finance['sales_tax_id'], q.finance['tax_on_shipping_rate']) == (0, 0, None)
