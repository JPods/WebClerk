"""The eight routes the range-query pattern swallowed, opened one view at a time after a look
(Bill, 2026-11-29). Each look found the view open to any login, so each is gated before its
prefix opens. The products views that were already reachable had the same hole.

- products (BOM, serials, inventory): any login, a customer included, created BOM lines, issued,
  returned and re-statused serials, searched serials by customer, and read inventory layers with
  costs. Now operations roles only: the six employee roles and agent (access.OPERATIONS_ROLES).

2026-12-25 (fix seat w1): the routes among these that nothing called are removed, not gated
(tests/test_unneeded_doors_shut.py): docs/qa/, ai/episodes/review/bulk/, the serial receive,
reference, search, warranty, issue and return routes, the two BOM cost routes and
inventory/adjustments. What is left here is what a screen calls.
"""
import pytest
from django.urls import resolve
from rest_framework.test import APIClient

from apps.core.models import Contact

pytestmark = pytest.mark.django_db

SHADOWED = [
    ('/wcapi/products/items/1/bom/', 'BOMListCreateView'),
    ('/wcapi/products/items/1/serials/', 'SerialListByItemView'),
    ('/wcapi/products/serials/1/history/', 'SerialHistoryView'),
    ('/wcapi/products/serials/1/status/', 'SerialStatusChangeView'),
]

PRODUCTS = [
    ('get', '/wcapi/products/items/1/bom/'), ('post', '/wcapi/products/items/1/bom/'),
    ('get', '/wcapi/products/items/1/bom/expand/'), ('get', '/wcapi/products/items/1/bom/where-used/'),
    ('get', '/wcapi/products/bom/1/'),
    ('get', '/wcapi/products/items/1/serials/'), ('get', '/wcapi/products/serials/1/history/'),
    ('post', '/wcapi/products/serials/1/status/'),
    ('get', '/wcapi/products/items/inventory/'), ('get', '/wcapi/products/inventory/layers/'),
]


def _client(role, **extra):
    user = Contact.objects.create(email=f'{role}-{Contact.objects.count()}@example.com', role=role, **extra)
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _call(client, method, path):
    return getattr(client, method)(path, {}, format='json')


@pytest.mark.parametrize('path,view', SHADOWED)
def test_each_route_reaches_its_view(path, view):
    match = resolve(path)
    assert getattr(match.func, 'view_class', match.func).__name__ == view


@pytest.mark.parametrize('role', ['customer', 'vendor', 'rep', 'user'])
@pytest.mark.parametrize('method,path', PRODUCTS)
def test_products_are_for_operations_roles(role, method, path):
    response = _call(_client(role, is_staff=True), method, path)
    assert response.status_code == 403, (path, response.status_code)


@pytest.mark.parametrize('role', ['warehouse', 'production', 'agent', 'admin'])
@pytest.mark.parametrize('method,path', [('get', '/wcapi/products/items/1/serials/'),
                                         ('get', '/wcapi/products/inventory/layers/')])
def test_operations_roles_pass(role, method, path):
    assert _call(_client(role), method, path).status_code != 403
