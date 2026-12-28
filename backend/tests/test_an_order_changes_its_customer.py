"""An order given another customer takes that customer's terms and price level, and one with an invoice keeps its
customer (L2a-023; Bill, Q810: "only if there are no invoices. Change to new customer.")."""
import pytest

from apps.accounts.models import Term
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.orgs.models import Customer
from apps.transactions.models import Invoice, InvoiceLine, Order, OrderLine

pytestmark = pytest.mark.django_db


@pytest.fixture
def two():
    from apps.core.models import Setting
    from apps.core.services import definition
    for ida in ('N30', 'N60'):
        Term.objects.get_or_create(ida=ida, defaults={'name': ida, 'is_active': True})
    model = Setting.objects.get(purpose='wc:model', parent_model='order')      # no company default hides it
    defaults = {**(model.config.get('defaults') or {})}
    defaults['fields'] = {k: v for k, v in (defaults.get('fields') or {}).items() if k not in ('terms', 'price_level')}
    Setting.objects.filter(pk=model.pk).update(config={**model.config, 'defaults': defaults})
    definition.clear('order')
    yield (Customer.objects.create(company='Ann', terms='N60', price_level='wholesale'),
           Customer.objects.create(company='Bob', terms='N30', price_level='distributor'),
           Customer.objects.create(company='Cy', terms='', price_level=''))
    definition.clear('order')


def _save(**data):
    out = save_record(Actor.system(), data, model_key='order')
    out.obj.refresh_from_db()
    return out


def test_it_takes_the_new_customers_and_says_so(two):
    ann, bob, cy = two
    order = _save(customer=ann.pk).obj
    assert (order.terms, order.price_level) == ('N60', 'wholesale')
    moved = _save(id=order.pk, customer=bob.pk)
    assert (moved.obj.terms, moved.obj.price_level) == ('N30', 'distributor')
    assert any('Terms changed from N60 to N30' in m for m in moved.messages), moved.messages
    assert any('Price level changed from wholesale to distributor' in m for m in moved.messages)
    bare = _save(id=order.pk, customer=cy.pk)
    assert (bare.obj.terms, bare.obj.price_level) == ('', 'retail')            # never Bob's
    named = _save(id=order.pk, customer=ann.pk, terms='N30').obj
    assert (named.terms, named.price_level) == ('N30', 'wholesale')            # what the person typed stands


def test_one_with_an_invoice_keeps_its_customer(two):
    ann, bob, _cy = two
    order = _save(customer=ann.pk).obj
    invoice = Invoice.objects.create(parent_model='order', parent_id=order.pk, customer_id=ann.pk)
    with pytest.raises(Refused) as refused:
        _save(id=order.pk, customer=bob.pk)
    said = refused.value
    assert (said.status, said.code) == (409, 'order_has_invoices')
    assert invoice.ida in said.message and 'Make a new order' in said.message
    order.refresh_from_db()
    assert (order.customer_id, order.terms) == (ann.pk, 'N60')
    assert _save(id=order.pk, customer=ann.pk, terms='N30').obj.terms == 'N30'     # the same customer is no change
    Invoice.objects.filter(pk=invoice.pk).delete()
    assert _save(id=order.pk, customer=bob.pk).obj.customer_id == bob.pk


def test_an_invoice_that_only_a_line_joins_to_the_order_counts(two):
    ann, bob, _cy = two
    order = _save(customer=ann.pk).obj
    line = OrderLine.objects.create(order=order, quantity={'active': 1}, price={'unit': 1})
    InvoiceLine.objects.create(invoice=Invoice.objects.create(customer_id=ann.pk), refs={'source': {'order_line_id': line.pk}})
    with pytest.raises(Refused) as refused:
        _save(id=order.pk, customer=bob.pk)
    assert refused.value.code == 'order_has_invoices'


def test_a_customer_picked_first_keeps_terms_already_typed(two):
    order = Order.objects.create(terms='N60')
    assert _save(id=order.pk, customer=two[2].pk).obj.terms == 'N60'
