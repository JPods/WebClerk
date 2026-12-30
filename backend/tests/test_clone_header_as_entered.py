"""A clone's header is the header of a document entered today (Bill, 2026-12-30).

"Clones copy line items with discounts, but in other respects is the sames as manually entering the lines in a new
transaction record. Price_point is set by the customer's."

The copy takes who it is for and its lines from the source. Everything else on its header is what + Add and choosing
that customer give today: the customer's price level (whatever the source carried), terms, tax, addresses, contact,
and a new document's dates and shipping. Each test makes the copy and, beside it, the same document entered through
the save door, and holds the two headers equal field for field.
"""
import pytest

from apps.core.models import Contact
from apps.core.services.door import Actor
from apps.core.services.new import new_record
from apps.core.services.save import save_record
from apps.orgs.models import Customer, Vendor
from tests.command_roles import login, shipped_access  # noqa: F401
from tests.test_clone_as_if_entered import _client, _clone, _copy

pytestmark = pytest.mark.django_db

PRICES = {'base': 100, 'retail': 100, 'wholesale': 75}
#: What is the record's own and never the same on two records, or is compared apart (totals), or is the note of
#: where the copy came from (refs) and of the commands run on it (comments, the process channel).
OWN = {'id', 'uuid', 'ida', 'dt_created', 'dt_modified', 'version', 'metadata', 'refs', 'comments', 'search_vector',
       'totals', 'line_increment', 'times_used', 'dt_last_used',
       # A copy is made at 'planned', where a document's lifecycle starts (m26; the screen says so); + Add leaves 'new'.
       'status',
       # Counted from the moment the record is made: the two are made a moment apart (_needed_as_new holds it).
       'dt_needed'}
#: What the source carried, none of it the customer's own: a person typed each on that document.
TYPED = {'price_level': 'retail', 'terms': 'N10', 'dt_needed': 1798761600000, 'attention': 'Old Attention',
         'finance': {'sales_tax_rate': 8.0, 'exchange_rate': 1.25},
         'shipping': {'method': 'air', 'instructions': 'Dock 4, before noon'},
         'addresses': {'bill_to': {'company': 'An Old Name', 'full_address': '1 Former Street'},
                       'ship_to': {'company': 'A Drop Shipment', 'full_address': '9 Elsewhere Road'}}}


def _models(model_key):
    from apps.transactions.models import Invoice, InvoiceLine, Order, OrderLine, Purchase, PurchaseLine, Quote, QuoteLine
    return {'order': (Order, OrderLine), 'invoice': (Invoice, InvoiceLine), 'quote': (Quote, QuoteLine),
            'purchase': (Purchase, PurchaseLine)}[model_key]


def _item():
    from apps.products.models import Item
    item = Item.objects.create(name='Widget', ida='HE-1', quantity={'on_hand': 500}, security_level=1)
    type(item).objects.filter(pk=item.pk).update(price=dict(PRICES), cost={'standard': 40, 'avg': 40, 'last': 40})
    item.refresh_from_db()
    return item


def _buyer():
    """A wholesale customer with terms, an address and a primary contact of its own."""
    from apps.accounts.models import Term
    for ida in ('N10', 'N45'):
        Term.objects.get_or_create(ida=ida, defaults={'name': ida, 'is_active': True})
    buyer = Customer.objects.create(company='ZZ Wholesale Buyer', price_level='wholesale', terms='N45', security_level=1,
                                    addresses={'bill_to': {'company': 'ZZ Wholesale Buyer', 'full_address': '5 Present Way'}})
    ann = Contact.objects.create(email='ann@zzwholesale.test', name_first='Ann', name_last='Buyer', attention='Ann Buyer',
                                 customer_id=buyer.pk, security_level=1)
    Customer.objects.filter(pk=buyer.pk).update(contact_id=ann.pk)
    buyer.refresh_from_db()
    return buyer, ann


def _source(model_key, buyer, item, **more):
    """A document of that customer's, written when a person had typed another price level, terms, tax, exchange
    rate, shipping, addresses, a needed-by date and another contact onto it."""
    header_cls, line_cls = _models(model_key)
    other = Contact.objects.create(email='old@zzwholesale.test', name_first='Old', name_last='Contact', security_level=1)
    typed = dict(TYPED, **({'dt_due': 1798761600000} if model_key == 'quote' else {}), **more)
    doc = header_cls.objects.create(customer_id=buyer.pk, contact_id=other.pk, security_level=1, status='released', **typed)
    line_cls.objects.create(**{model_key: doc}, line_number=10, item_fk=item, quantity={'active': 3}, price_level='retail',
                            item={'item_id': item.pk, 'ida_item': item.ida, 'description': 'Widget, as they call it'},
                            price={'unit': 100.0, 'discount_percent': 10.0, 'precision': 2}, cost={'unit': 40.0})
    doc.refresh_from_db()
    return doc


def _entered(actor, model_key, party: dict, lines: list):
    """+ Add, then the customer chosen and the lines typed: what a person does on the form, through the door."""
    header_cls, _line_cls = _models(model_key)
    made = header_cls.objects.get(pk=new_record(actor, model_key, {}).obj_id)
    save_record(actor, {**party, 'lines': lines}, model_key=model_key, record_id=made.pk, expected_version=made.version)
    made.refresh_from_db()
    return made


def _header(doc) -> dict:
    return {f.attname: getattr(doc, f.attname) for f in doc._meta.concrete_fields if f.name not in OWN and f.attname not in OWN}


def _needed_as_new(copy, fresh) -> bool:
    """The copy's needed-by date is a new document's: the same as the one entered beside it, to the minute."""
    return (copy.dt_needed is None) == (fresh.dt_needed is None) and abs((copy.dt_needed or 0) - (fresh.dt_needed or 0)) < 60000


def _line(doc):
    [line] = list(doc.lines.all())
    return line


@pytest.mark.parametrize('model_key', ['quote', 'order', 'invoice'])
@pytest.mark.parametrize('role', ['superuser', 'sales'])
def test_the_copys_header_is_the_header_of_the_same_document_entered_today(role, model_key, shipped_access, model_defaults):  # noqa: F811
    buyer, ann = _buyer()
    item = _item()
    source = _source(model_key, buyer, item)
    person, client = _client(role)
    copy, result = _copy(_clone(client, source), source)
    fresh = _entered(Actor(user=person, kind='user', source='wcapi'), model_key, {'customer_id': buyer.pk}, [
        {'line_number': 10, 'item': {'item_id': item.pk, 'ida_item': item.ida, 'description': 'Widget, as they call it'},
         'quantity': {'active': 3}, 'price': {'discount_percent': 10.0}, '_dirty': True}])
    assert _header(copy) == _header(fresh) and _needed_as_new(copy, fresh)
    assert copy.status == 'planned'
    # Said by name, so a change to what entry fills is seen here and not only in the comparison.
    assert copy.customer_id == buyer.pk and copy.contact_id == ann.pk
    assert (copy.price_level, copy.terms) == ('wholesale', 'N45')
    assert (copy.addresses or {}).get('bill_to', {}).get('full_address') == '5 Present Way'
    assert (copy.addresses or {}).get('ship_to', {}).get('full_address') != '9 Elsewhere Road'
    assert (copy.finance or {}).get('sales_tax_rate') != 8.0 and (copy.finance or {}).get('exchange_rate') != 1.25
    assert (copy.shipping or {}).get('instructions') != 'Dock 4, before noon'
    assert copy.attention != 'Old Attention' and copy.dt_needed != source.dt_needed
    assert model_key != 'quote' or copy.dt_due != source.dt_due
    # The price follows the customer's level: 75, where the source's line was 100 at retail. The discount is kept.
    line = _line(copy)
    assert (line.price['unit'], line.price['discount_percent'], line.price_level) == (75.0, 10.0, 'wholesale')
    assert line.totals['amount'] == 202.5                       # 3 at 75.00 less 10%
    assert {k: copy.totals.get(k) for k in ('amount', 'discount', 'tax', 'total')} == \
           {k: fresh.totals.get(k) for k in ('amount', 'discount', 'tax', 'total')}
    assert any('as on a new' in m and 'terms, price level, tax' in m for m in result['messages'])
    source.refresh_from_db()
    assert (source.price_level, source.terms, _line(source).price['unit']) == ('retail', 'N10', 100.0)


def test_the_price_level_is_the_customers_now_when_it_has_changed_since(shipped_access, model_defaults):  # noqa: F811
    """The source was written when the customer was retail and carries retail; the customer is wholesale today."""
    buyer, _ann = _buyer()
    Customer.objects.filter(pk=buyer.pk).update(price_level='retail')
    item = _item()
    source = _source('order', buyer, item)
    Customer.objects.filter(pk=buyer.pk).update(price_level='wholesale')
    copy, _result = _copy(_clone(login('sales')[1], source), source)
    assert copy.price_level == 'wholesale' and _line(copy).price['unit'] == 75.0


def test_a_purchases_copy_takes_its_vendors_terms_today(model_defaults):
    from apps.accounts.models import Term
    for ida in ('N10', 'N45'):
        Term.objects.get_or_create(ida=ida, defaults={'name': ida, 'is_active': True})
    header_cls, line_cls = _models('purchase')
    item = _item()
    seller = Vendor.objects.create(company='ZZ Supplier', terms='N45', security_level=1)
    source = header_cls.objects.create(vendor_id=seller.pk, security_level=1, terms='N10', dt_needed=1798761600000,
                                       shipping={'instructions': 'Dock 4, before noon'})
    line_cls.objects.create(purchase=source, line_number=10, item_fk=item, quantity={'active': 5},
                            item={'item_id': item.pk, 'ida_item': item.ida}, cost={'unit': 30.0, 'discount_percent': 10.0})
    person, client = _client('superuser')
    copy, _result = _copy(_clone(client, source), source)
    fresh = _entered(Actor(user=person, kind='user', source='wcapi'), 'purchase', {'vendor_id': seller.pk}, [
        {'line_number': 10, 'item': {'item_id': item.pk, 'ida_item': item.ida}, 'quantity': {'active': 5},
         'cost': {'discount_percent': 10.0}, '_dirty': True}])
    assert _header(copy) == _header(fresh) and _needed_as_new(copy, fresh)
    assert copy.vendor_id == seller.pk and copy.terms == 'N45' and copy.dt_needed != source.dt_needed
    assert (copy.shipping or {}).get('instructions') != 'Dock 4, before noon'
    assert _line(copy).cost['discount_percent'] == 10.0


def test_the_documents_own_discount_is_kept_and_its_other_charges_are_not(shipped_access, model_defaults):  # noqa: F811
    """Q891: "keep the discount". Shipping and other charges typed on the source are not a discount."""
    buyer, _ann = _buyer()
    source = _source('order', buyer, _item(), allocations={'discount_percent': 5.0, 'shipping': 30.0, 'other': 12.0})
    copy, _result = _copy(_clone(login('sales')[1], source), source)
    assert copy.allocations.get('discount_percent') == 5.0
    assert not copy.allocations.get('shipping') and not copy.allocations.get('other')
