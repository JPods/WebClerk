"""A production note is an Action on the order, purpose 'production', made as the person acting and
linked by refs.links.order (the lead, 2026-11-30; family 7 A)."""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.models.action import Action
from apps.core.models.log import Log

pytestmark = pytest.mark.django_db


@pytest.fixture
def order():
    from apps.orgs.models import Customer
    from apps.transactions.models import Order
    customer = Customer.objects.create(company='Build Co')
    return Order.objects.create(customer_id=customer.pk, security_level=1, status='released', priority='2')


def _manage(user, **params):
    client = APIClient()
    client.force_authenticate(user=user)
    return client.post('/wcapi/_manage/', {'action': 'record_production_action', 'params': params}, format='json')


def test_the_note_is_the_orders_and_the_persons(order):
    person = Contact.objects.create(email='maker@example.com', role='admin')
    r = _manage(person, order_id=order.pk, action_text='QC passed', assigned_to=person.pk)
    assert r.status_code == 200, r.content
    a = Action.objects.get(pk=r.json()['data']['action_id'])
    assert a.purpose == 'production' and a.action == {'en': 'QC passed'}
    assert (a.status, a.kanban_column) == ('open', 'InProcess')
    links = a.refs['links']
    assert [e['id'] for e in links['order']] == [order.pk] and [e['id'] for e in links['customer']] == [order.customer_id]
    assert a.assigned_to[0]['id'] == person.pk
    entry = Log.objects.filter(purpose='audit', model_name__iexact='action', record_id=a.pk).order_by('pk').first()
    assert entry is not None and entry.user_id == person.pk                  # the person, not the system


def test_an_empty_note_is_refused(order):
    r = _manage(Contact.objects.create(email='e@example.com', role='admin'), order_id=order.pk, action_text='  ')
    assert r.status_code == 400 and 'action_text_required' in str(r.content)


def test_an_order_the_person_cannot_read_makes_nothing(order):
    from tests.test_order_commands import _grant
    _grant('order', 'production', {'view': ['id', 'status'], 'edit': ['status'], 'scope': {'id': -1}})
    before = Action.objects.count()
    r = _manage(Contact.objects.create(email='p@example.com', role='production'), order_id=order.pk, action_text='x')
    assert r.status_code in (403, 404)
    assert Action.objects.count() == before


def test_an_order_whose_customer_link_is_one_object_without_an_id_still_takes_a_note(order):
    """Found in the browser, 2026-11-30: demo orders hold refs.links.customer as one object with no
    id, and the note failed with a ValueError. The customer is then read from the order's own field."""
    from apps.transactions.models import Order
    Order.objects.filter(pk=order.pk).update(refs={'links': {'item': [], 'customer': {'ida': '5613', 'company': 'Build Co'}}})
    person = Contact.objects.create(email='maker2@example.com', role='admin')
    r = _manage(person, order_id=order.pk, action_text='Material drawn')
    assert r.status_code == 200, r.content
    links = Action.objects.get(pk=r.json()['data']['action_id']).refs['links']
    assert [e['id'] for e in links['customer']] == [order.customer_id]


def test_an_order_with_no_priority_still_takes_a_note(order):
    """Found in the browser, 2026-11-30: priority '0' is on no Action list, and the note was refused."""
    from apps.transactions.models import Order
    Order.objects.filter(pk=order.pk).update(priority='0')
    person = Contact.objects.create(email='maker3@example.com', role='admin')
    r = _manage(person, order_id=order.pk, action_text='Packed')
    assert r.status_code == 200, r.content
