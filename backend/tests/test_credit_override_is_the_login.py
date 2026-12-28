"""Going on past a customer's credit limit is recorded as the person signed in (L2b-049): the _manage action took
the person from the caller, and any model."""
import pytest

from apps.orgs.models import Customer
from apps.transactions.models import Invoice, Order, Purchase
from tests.command_roles import login, run, shipped_access  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def buyer(shipped_access):  # noqa: F811
    return Customer.objects.create(security_level=1, company='Ann')


@pytest.mark.parametrize('model', [Order, Invoice])
def test_the_login_is_recorded_whoever_the_caller_names(buyer, model):
    doc = model.objects.create(security_level=1, customer_id=buyer.pk, terms='N30')
    person, client = login('sales')
    answer = run(client, model._meta.model_name, doc.pk, 'acknowledge_credit',
                 {'reason': 'long customer', 'contact_id': 1, 'acknowledged_by': 1})
    assert answer.status_code == 200, answer.content
    doc.refresh_from_db()
    [warning] = doc.metadata['credit_warnings']
    assert (warning['acknowledged_by'], warning['reason'], warning['type']) == (person.pk, 'long customer', 'over_limit')


def test_not_a_rep_not_a_purchase_and_not_without_a_customer(buyer):
    order = Order.objects.create(security_level=1, customer_id=buyer.pk)
    assert run(login('rep')[1], 'order', order.pk, 'acknowledge_credit').status_code in (403, 404)
    purchase = Purchase.objects.create(security_level=1)
    assert run(login('admin')[1], 'purchase', purchase.pk, 'acknowledge_credit').status_code >= 400
    nobody = Order.objects.create(security_level=1)
    assert run(login('accounting')[1], 'order', nobody.pk, 'acknowledge_credit').status_code == 400
    order.refresh_from_db()
    assert not (order.metadata or {}).get('credit_warnings')
