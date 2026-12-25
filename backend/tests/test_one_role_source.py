"""contact.role is a login's one role (Bill, 2026-10-29; core.models audit step 3).

/me reports it as login does; contact.refs.roles claims nothing. Sign-up is in test_sign_up.py.
"""
import pytest
from django.utils.crypto import get_random_string
from rest_framework.test import APIClient

from apps.core.models import Contact


def _me(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client.get('/wcapi/me/').json()['data']['user']


@pytest.mark.django_db
def test_me_reads_the_role_not_refs():
    cust = Contact.objects.create(email=f'{get_random_string(8)}@example.com', role='customer',
                                  is_active=True, refs={'roles': ['user_vendor', 'admin']})
    me = _me(cust)
    assert me['roles'] == ['customer'] and me['is_portal'] is True

    clerk = Contact.objects.create(email=f'{get_random_string(8)}@example.com', role='user',
                                   is_active=True, refs={'roles': ['user_customer']})
    me = _me(clerk)
    assert me['roles'] == [] and me['is_portal'] is False            # 'user' is no role
