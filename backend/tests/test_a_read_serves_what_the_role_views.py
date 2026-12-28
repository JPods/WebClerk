"""A record read serves the fields the role views and nothing put back beside them: a contact's links
(S2-004), the inputs of a document's totals (S2-005)."""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from tests.test_side_doors_go_through_the_door import _grant

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _forget_access():
    from apps.core.services import access
    yield
    access.clear_cache()


def _client(role):
    client = APIClient()
    client.force_authenticate(user=Contact.objects.create(email=f'{role}-read@example.com', role=role))
    return client


def test_a_contact_read_holds_only_the_links_the_role_views():
    """refs was put back whole after the role's fields were chosen."""
    _grant('contact', 'sales', {'view': ['id', 'name_first', 'refs.tags'], 'edit': [], 'scope': {}})
    told = Contact.objects.create(email='told-box@example.com', role='customer', name_first='Told', security_level=1,
                                  refs={'tags': ['vip'], 'links': {'vendor': [{'id': 9, 'company': 'Secret Supply'}]}})
    answer = _client('sales').get(f'/wcapi/contact/{told.pk}/')
    assert answer.status_code == 200, answer.content
    assert answer.json()['data']['record']['id'] == told.pk
    assert 'Secret Supply' not in answer.content.decode()


@pytest.mark.parametrize('edit, served', [([], False), (['status'], True)])
def test_the_calculation_inputs_go_to_who_may_edit(edit, served):
    from apps.transactions.models import Order
    _grant('order', 'sales', {'view': ['id', 'ida', 'status', 'totals.total'], 'edit': edit, 'scope': {}})
    order = Order.objects.create(status='planned', security_level=1)
    data = _client('sales').get(f'/wcapi/order/{order.pk}/').json()['data']
    assert data['record']['id'] == order.pk and data['may_edit'] is served
    assert ('calc_context' in data['record']) is served
