"""Merging two records keeps what pointed at the one deleted (L1-038): an organization's orders, payments,
items and people go to the winner; a person's addresses do too. What a merge may not move refuses it whole."""
import json

import pytest
from django.utils.crypto import get_random_string

from apps.communications.models import Address, Email, Phone
from apps.core.models import Action, Contact
from apps.core.services import record_dedup
from apps.core.services.door import Actor, Refused
from apps.orgs.models import Customer, OrgBase, Vendor
from apps.products.models import Item
from apps.transactions.models import Cash, Invoice, Order, OrderLine, Purchase

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def journal(tmp_path, monkeypatch):
    monkeypatch.setattr(record_dedup, 'DEDUP_JOURNAL_DIR', tmp_path)
    return tmp_path


@pytest.fixture
def boss(django_user_model):
    return Actor(user=django_user_model.objects.create_superuser(
        email='merger@example.com', password=get_random_string(20), name_first='M', name_last='G'))


def _merge(actor, model, winner, *losers):
    return record_dedup.merge_records(actor, model, winner.pk, [x.pk for x in losers])


def test_a_merged_customers_documents_and_people_are_the_winners(boss):
    winner = Customer.objects.create(company='Acme', price_level='retail')
    loser = Customer.objects.create(company='Acme Inc', price_level='wholesale', attention='Pat')
    pat = Contact.objects.create(email='pat@example.com', name_first='Pat', customer=loser)
    order = Order.objects.create(customer=loser, price_level='wholesale', addresses={'ship_to': {'city': 'Tulsa'}})
    line = OrderLine.objects.create(order=order, quantity={'active': 3, 'remaining': 3}, price={'unit': 7.0})
    action = Action.objects.create(action={'en': 'Call'}, refs={'links': {'customer': [{'id': loser.pk, 'company': 'Acme Inc'}]}})

    assert _merge(boss, 'customer', winner, loser)['merged'] == 1

    assert not OrgBase.objects.filter(pk=loser.pk).exists()
    for row in (pat, order, line, action):
        row.refresh_from_db()
    assert (pat.customer_id, order.customer_id, line.customer_id) == (winner.pk,) * 3
    # who, not how much or where: no price and no address moved
    assert float(line.price['unit']) == 7.0 and order.price_level == 'wholesale'
    assert order.addresses['ship_to']['city'] == 'Tulsa'
    assert order.refs['links']['customer']['company'] == 'Acme'
    assert [e['id'] for e in action.refs['links']['customer']] == [winner.pk]
    winner.refresh_from_db()
    assert winner.attention == 'Pat' and winner.config['merged_records'][0]['id'] == loser.pk


def test_a_customer_with_a_payment_has_a_ledger_row_and_is_not_merged_away(boss):
    winner, loser = Customer.objects.create(company='Acme'), Customer.objects.create(company='Acme Inc')
    paid = Cash.objects.create(customer=loser, amount=25, available=25)
    with pytest.raises(Refused) as caught:
        _merge(boss, 'customer', winner, loser)
    assert caught.value.code == 'merge_refused' and 'ledger row' in caught.value.message
    paid.refresh_from_db()
    assert paid.customer_id == loser.pk


def test_a_merged_vendors_purchases_and_items_are_the_winners(boss):
    winner, loser = Vendor.objects.create(company='Bolt'), Vendor.objects.create(company='Bolt Co')
    bought = Purchase.objects.create(vendor=loser)
    item = Item.objects.create(name='Bolt', sku='MERGE-BOLT', vendor=loser)
    _merge(boss, 'vendor', winner, loser)
    bought.refresh_from_db(), item.refresh_from_db()
    assert (bought.vendor_id, item.vendor_id) == (winner.pk, winner.pk)


def test_the_open_order_of_one_loser_moves_and_a_posted_invoice_of_the_next_undoes_it_all(boss):
    winner, one, two = [Customer.objects.create(company=n) for n in ('Win', 'One', 'Two')]
    order, invoice = Order.objects.create(customer=one), Invoice.objects.create(customer=two)
    Invoice.objects.filter(pk=invoice.pk).update(dt_journaled=1_798_000_000_000)
    with pytest.raises(Refused) as caught:
        _merge(boss, 'customer', winner, one, two)
    assert caught.value.status == 409 and 'nor merged into another' in caught.value.message
    order.refresh_from_db(), invoice.refresh_from_db()
    assert (order.customer_id, invoice.customer_id) == (one.pk, two.pk)


def test_a_merged_persons_addresses_and_their_place_as_primary_are_the_winners(boss):
    org = Customer.objects.create(company='Their Co')
    loser = Contact.objects.create(email='p.smith@example.com', name_first='P', name_last='Smith', customer=org)
    winner = Contact.objects.create(name_first='P', name_last='Smith')
    phone = Phone.objects.create(contact=loser, number='4055551234')
    address = Address.objects.create(contact=loser, address1='1 Main', city='Tulsa')
    OrgBase.objects.filter(pk=org.pk).update(contact_id=loser.pk)
    order, action = Order.objects.create(customer=org, contact=loser), Action.objects.create(contact_id=loser.pk)

    _merge(boss, 'contact', winner, loser)

    for row in (winner, phone, address, org, order, action):
        row.refresh_from_db()
    assert (phone.contact_id, address.contact_id, org.contact_id, order.contact_id, action.contact_id) == (winner.pk,) * 5
    assert list(Email.objects.filter(email='p.smith@example.com').values_list('contact_id', flat=True)) == [winner.pk]
    assert winner.email == 'p.smith@example.com' and winner.customer_id == org.pk


def test_a_contact_on_a_posted_document_is_not_merged_away(boss):
    loser, winner = Contact.objects.create(email='on.it@example.com'), Contact.objects.create(email='kept@example.com')
    invoice = Invoice.objects.create(customer=Customer.objects.create(company='Billed Co'), contact=loser)
    Invoice.objects.filter(pk=invoice.pk).update(dt_journaled=1_798_000_000_000)
    with pytest.raises(Refused) as caught:
        _merge(boss, 'contact', winner, loser)
    assert caught.value.code == 'merge_refused' and '1 posted' in caught.value.message
    assert Contact.objects.filter(pk=loser.pk).exists()


def test_an_item_something_points_at_is_not_merged_away_and_a_bare_one_is(boss, journal):
    winner, used, bare = [Item.objects.create(name='Nut', sku=f'MERGE-NUT-{n}') for n in range(3)]
    line = OrderLine.objects.create(order=Order.objects.create(), item_fk=used, quantity={'active': 1})
    with pytest.raises(Refused) as caught:
        _merge(boss, 'item', winner, used)
    assert caught.value.code == 'merge_refused'
    line.refresh_from_db()
    assert line.item_fk_id == used.pk
    assert [json.loads(x)['action'] for f in journal.iterdir() for x in f.read_text().splitlines()] == ['merge_refused']
    assert _merge(boss, 'item', winner, bare)['merged'] == 1
