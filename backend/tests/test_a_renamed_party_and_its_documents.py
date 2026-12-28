"""A renamed customer's unposted documents take the new name; a posted one keeps its own (Bill, Q798)."""
import pytest

from apps.core.services.door import Actor
from apps.core.services.save import save_record
from apps.orgs.models import Customer, Vendor
from apps.transactions.models import Cash, Invoice, Order, Purchase

pytestmark = pytest.mark.django_db


def _made(model, org, party='customer'):
    return save_record(Actor.system(), {party: org.pk}, model_key=model._meta.model_name).obj


def _names(doc):
    doc.refresh_from_db()
    return doc.company['name'], (doc.addresses.get('bill_to') or {}).get('company')


def test_unposted_documents_take_the_name_and_posted_ones_keep_it():
    ann = Customer.objects.create(company='Ann')
    order, posted = _made(Order, ann), _made(Invoice, ann)
    assert _names(order) == ('Ann', 'Ann')
    Invoice.objects.filter(pk=posted.pk).update(dt_journaled=1)
    drop = _made(Order, ann)
    Order.objects.filter(pk=drop.pk).update(addresses={**drop.addresses, 'ship_to': {'company': 'Job Site'}})
    version = Order.objects.get(pk=order.pk).version

    out = save_record(Actor.system(), {'id': ann.pk, 'company': 'Ann & Sons'}, model_key='customer')

    assert any('2 unposted documents renamed to Ann & Sons' in m for m in out.messages), out.messages
    assert _names(order) == ('Ann & Sons', 'Ann & Sons') and order.version == version + 1
    assert _names(drop)[0] == 'Ann & Sons' and drop.addresses['ship_to']['company'] == 'Job Site'
    assert _names(posted) == ('Ann', 'Ann')
    save_record(Actor.system(), {'id': posted.pk, 'comments': {'public': 'thanks'}, 'company': {'name': 'Typed'}},
                model_key='invoice')
    assert _names(posted) == ('Ann', 'Ann')


def test_a_payment_does_the_same():
    ann = Customer.objects.create(company='Ann')
    due, posted = (Cash.objects.create(amount='5', customer_id=ann.pk) for _ in range(2))
    Cash.objects.filter(pk=posted.pk).update(dt_journaled=1)
    save_record(Actor.system(), {'id': ann.pk, 'company': 'Ann & Sons'}, model_key='customer')
    due.refresh_from_db(), posted.refresh_from_db()
    assert (due.company['name'], posted.company['name']) == ('Ann & Sons', 'Ann')


def test_a_vendors_purchase_follows_too():
    mill = Vendor.objects.create(company='Mill')
    purchase = _made(Purchase, mill, 'vendor')
    save_record(Actor.system(), {'id': mill.pk, 'company': 'New Mill'}, model_key='vendor')
    assert _names(purchase)[0] == 'New Mill'
