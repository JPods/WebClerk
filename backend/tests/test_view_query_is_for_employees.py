"""`_view` reads a registered Postgres view with raw SQL and no row scope or field lists (security
audit M10): every row of it to any login. It is an all-customer report, so employees only (the
lead's ruling 1, 2026-11-29): the six employee roles and superuser, by the login's own role.
"""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact

pytestmark = pytest.mark.django_db


def _client(role, **extra):
    user = Contact.objects.create(email=f'{role}-{Contact.objects.count()}@example.com', role=role, **extra)
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.mark.parametrize('role', ['customer', 'buyer', 'vendor', 'manufacturer', 'rep', 'agent', 'user'])
def test_outside_the_employees_it_is_refused(role):
    response = _client(role, is_staff=True).get('/wcapi/_view/', {'view': 'agenda'})
    assert response.status_code == 403, response.content
    assert 'employees' in str(response.content)


@pytest.mark.parametrize('role', ['admin', 'accounting', 'sales', 'production', 'warehouse', 'support'])
def test_an_employee_reaches_the_registry(role):
    # No view is registered on the test database: the answer is the registry's 404, past the gate.
    response = _client(role).get('/wcapi/_view/', {'view': 'agenda'})
    assert response.status_code == 404, response.content
