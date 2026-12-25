"""The eight routes the range-query pattern swallowed, opened one view at a time after a look
(Bill, 2026-11-29). Each look found the view open to any login, so each is gated before its
prefix opens. The products views that were already reachable had the same hole.

- products (BOM, serials, inventory): any login, a customer included, created BOM lines, issued,
  returned and re-statused serials, searched serials by customer, and read inventory layers with
  costs. Now operations roles only: the six employee roles and agent (access.OPERATIONS_ROLES).
- docs/qa/<model>/<id>/: any login read the QA answers of any record. Now staff roles.
- ai/episodes/review/bulk/: the Django is_staff flag, which sets a security level and is not
  admin (Bill, 2026-09-23). Now admin.
"""
import pytest
from django.urls import resolve
from rest_framework.test import APIClient

from apps.core.models import Contact

pytestmark = pytest.mark.django_db

SHADOWED = [
    ('/wcapi/ai/episodes/review/bulk/', 'EpisodeBulkReviewView'),
    ('/wcapi/docs/qa/order/1/', 'ParentQAView'),
    ('/wcapi/products/items/1/bom/', 'BOMListCreateView'),
    ('/wcapi/products/items/1/serials/', 'SerialListByItemView'),
    ('/wcapi/products/serials/1/issue/', 'SerialIssueView'),
    ('/wcapi/products/serials/1/return/', 'SerialReturnView'),
    ('/wcapi/products/serials/1/history/', 'SerialHistoryView'),
    ('/wcapi/products/serials/1/status/', 'SerialStatusChangeView'),
]

PRODUCTS = [
    ('get', '/wcapi/products/items/1/bom/'), ('post', '/wcapi/products/items/1/bom/'),
    ('post', '/wcapi/products/items/1/bom/recalc-cost/'), ('get', '/wcapi/products/items/1/bom/expand/'),
    ('get', '/wcapi/products/items/1/bom/where-used/'), ('post', '/wcapi/products/items/1/bom/propagate-cost/'),
    ('get', '/wcapi/products/bom/1/'),
    ('get', '/wcapi/products/items/1/serials/'), ('post', '/wcapi/products/items/1/serials/receive/'),
    ('post', '/wcapi/products/items/1/serials/reference/'), ('get', '/wcapi/products/serials/search/'),
    ('get', '/wcapi/products/serials/warranty/'), ('post', '/wcapi/products/serials/1/issue/'),
    ('post', '/wcapi/products/serials/1/return/'), ('get', '/wcapi/products/serials/1/history/'),
    ('post', '/wcapi/products/serials/1/status/'),
    ('get', '/wcapi/products/items/inventory/'), ('get', '/wcapi/products/inventory/adjustments/'),
    ('get', '/wcapi/products/inventory/layers/'),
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
                                         ('get', '/wcapi/products/inventory/layers/'),
                                         ('get', '/wcapi/products/serials/search/')])
def test_operations_roles_pass(role, method, path):
    assert _call(_client(role), method, path).status_code != 403


@pytest.mark.parametrize('role', ['customer', 'vendor', 'user'])
def test_qa_answers_are_for_staff(role):
    assert _client(role).get('/wcapi/docs/qa/order/1/').status_code == 403


def test_staff_read_qa_answers():
    # Past the role gate; there is no order 1 here, and a record not seen is not found.
    assert _client('production').get('/wcapi/docs/qa/order/1/').status_code == 404


@pytest.mark.parametrize('role', ['sales', 'support', 'agent'])
def test_bulk_episode_review_is_admin_even_with_the_staff_flag(role):
    response = _client(role, is_staff=True).post('/wcapi/ai/episodes/review/bulk/', {'reviews': []}, format='json')
    assert response.status_code == 403


def test_an_admin_bulk_reviews():
    response = _client('admin').post('/wcapi/ai/episodes/review/bulk/', {'reviews': []}, format='json')
    assert response.status_code != 403, response.content
