"""A link holds the id of a record. An empty object or list, true, and 0 are none, and each was a 500 from the database."""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.orgs.models import Customer
from apps.transactions.models import Cash, Order, OrderLine

pytestmark = pytest.mark.django_db


@pytest.fixture
def client(db):
    client = APIClient()
    client.force_authenticate(user=Contact.objects.create(email='ann@staff.test', role='admin', is_staff=True, name_first='Ann'))
    return client


@pytest.fixture
def buyer(db):
    return Contact.objects.create(email='z@customer.test')


def _of(model, buyer):
    customer = Customer.objects.create(company='C')
    if model == 'order':
        return Order.objects.create(contact_id=buyer.pk, customer=customer)
    return Cash.objects.create(type='cash-in', amount=1, contact_id=buyer.pk, customer=customer)


@pytest.mark.parametrize('value', [{}, [], [1], {'id': 0}, {'id': {}}, {'ida': 'X'}, 0, '0', -1, True, False])
@pytest.mark.parametrize('model, field', [('order', 'customer_id'), ('order', 'contact_id'), ('order', 'customer'), ('cash', 'customer_id')])
def test_a_value_that_names_no_record_is_refused_with_what_to_send(client, buyer, model, field, value):
    record = _of(model, buyer)
    answer = client.patch(f'/wcapi/{model}/{record.pk}/', {field: value}, format='json')
    assert answer.status_code == 400 and 'is not the id of a record. Send the id of one' in str(answer.json()), answer.content
    held = record.customer_id, record.contact_id
    record.refresh_from_db()
    assert (record.customer_id, record.contact_id) == held


@pytest.mark.parametrize('value', [{}, []])
def test_a_cash_contact_is_a_number_and_an_empty_object_is_none(client, buyer, value):
    record = _of('cash', buyer)
    answer = client.patch(f'/wcapi/cash/{record.pk}/', {'contact_id': value}, format='json')
    assert answer.status_code == 400 and 'contact_id' in str(answer.json()), answer.content


def test_a_record_an_id_and_an_emptied_link_save_as_before(client, buyer):
    order, other = _of('order', buyer), Customer.objects.create(company='D')
    for value, holds in ((other.pk, other.pk), ('', None), (str(other.pk), other.pk), ({'id': ''}, None),
                         ({'id': other.pk, 'ida': 'D', 'name': 'D'}, other.pk)):
        answer = client.patch(f'/wcapi/order/{order.pk}/', {'customer_id': value}, format='json')
        order.refresh_from_db()
        assert answer.status_code == 200 and order.customer_id == holds, answer.content


@pytest.mark.parametrize('value', [0, {'id': 0}, []])
def test_a_link_on_a_line_too(client, buyer, value):
    order = _of('order', buyer)
    line = OrderLine.objects.create(order=order, item={'description': 'x'}, quantity={'active': 1})
    links = [f.attname for f in OrderLine._meta.fields if f.is_relation and f.name != 'order']
    for link in links:
        answer = client.patch(f'/wcapi/order/{order.pk}/', {'lines': [{'id': line.pk, '_dirty': True, link: value}]}, format='json')
        assert answer.status_code == 400 and 'is not the id of a record' in str(answer.json()), (link, answer.content)
    assert links


@pytest.mark.parametrize('value, said', [(1.5, 'is not the id of a record'), ('1.5', 'is not the id of a record'), ('1e3', 'is not the id of a record'),
                                         ('\u0663', 'is not the id of a record'), ('\u00b2', 'is not the id of a record'),
                                         (99999999999999999999, 'is not the id of a record'), ('9' * 5000, 'is not the id of a record'),
                                         (987654321, 'there is no'), ('987654321', 'there is no'), ({'id': 987654321}, 'there is no')])
@pytest.mark.parametrize('where', ['customer_id', 'customer', 'line'])
def test_an_id_of_no_record_is_refused_and_was_a_500(client, buyer, where, value, said):
    order = _of('order', buyer)
    line = OrderLine.objects.create(order=order, item={'description': 'x'}, quantity={'active': 1})
    sent = {'lines': [{'id': line.pk, '_dirty': True, 'item_fk_id': value}]} if where == 'line' else {where: value}
    answer = client.patch(f'/wcapi/order/{order.pk}/', sent, format='json')
    assert answer.status_code == 400 and said in str(answer.json()), answer.content[:300]


def test_a_whole_number_with_a_point_is_its_id(client, buyer):
    order, other = _of('order', buyer), Customer.objects.create(company='D')
    assert client.patch(f'/wcapi/order/{order.pk}/', {'customer_id': float(other.pk)}, format='json').status_code == 200
    order.refresh_from_db()
    assert order.customer_id == other.pk


@pytest.mark.parametrize('value', [['void'], {'value': 'void', 'x': 1}])
def test_a_list_is_no_text(client, buyer, value):
    order = _of('order', buyer)
    answer = client.patch(f'/wcapi/order/{order.pk}/', {'status': value}, format='json')
    assert answer.status_code == 400 and 'holds text, not' in str(answer.json()), answer.content[:300]
