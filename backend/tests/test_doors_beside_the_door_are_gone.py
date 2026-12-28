"""Routes that wrote beside /wcapi/<model>/save/ or served beside it, and are gone (R-006, R-007, S2-011,
S1-007), and what still answers there."""
import secrets

import pytest
from django.urls import Resolver404, resolve
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.products.models import Item

pytestmark = pytest.mark.django_db


def _admin():
    client = APIClient()
    client.force_authenticate(user=Contact.objects.create(email='gone-doors@example.com', role='admin'))
    return client


def _own_view(path):
    """The view of our own that answers the path; the generic wcapi routes answer any name."""
    try:
        view = resolve(path).func
        return getattr(getattr(view, 'cls', view), '__name__', None)
    except Resolver404:
        return None


@pytest.mark.parametrize('path, was', [
    ('/wcapi/token/', 'RoleTokenObtainPairView'),
    ('/wcapi/cash/1/status/', 'cash_status'),
    ('/wcapi/products/serials/1/status/', 'SerialStatusChangeView'),
    ('/wcapi/products/bom/1/', 'BOMDetailView'),
])
def test_the_route_is_gone(path, was):
    assert _own_view(path) != was


def test_a_password_buys_no_token_at_the_second_sign_in():
    word = secrets.token_hex(9)
    person = Contact.objects.create_user(email='second-door@example.com', password=word)
    answer = APIClient().post('/wcapi/token/', {'email': person.email, 'password': word}, format='json')
    assert answer.status_code >= 400 and 'access' not in answer.content.decode()


def test_the_parts_list_is_read_and_not_written_there():
    item = Item.objects.create(name='Kit', security_level=1)
    path = f'/wcapi/products/items/{item.pk}/bom/'
    assert _own_view(path) == 'BOMListView'
    client = _admin()
    assert client.get(path).status_code == 200
    for method in ('post', 'put', 'patch', 'delete'):
        assert getattr(client, method)(path, {'component_id': item.pk, 'quantity': 1}, format='json').status_code == 405
