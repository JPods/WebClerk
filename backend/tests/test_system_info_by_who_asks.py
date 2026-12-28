"""What /wcapi/_system_info/ says, by who asks (S1-011): a stranger is told which data set this is, and
nothing about what software answers."""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact

pytestmark = pytest.mark.django_db


def _told(role=None, **extra):
    client = APIClient()
    if role is not None:
        client.force_authenticate(user=Contact.objects.create(email=f'{role}-info@example.com', role=role, **extra))
    answer = client.get('/wcapi/_system_info/')
    assert answer.status_code == 200
    return answer.json()['data']


def test_a_stranger_is_told_which_data_set_and_nothing_else():
    told = _told()
    assert set(told) - {'message'} == {'data_set'} and set(told['data_set']) == {'id', 'name', 'is_demo'}


def test_a_customer_is_told_what_the_app_needs_and_not_the_server():
    told = _told('customer', is_staff=True)                      # the tick-box adds nothing (Q572)
    assert {'instance_uuid', 'wchq', 'json_limits'} <= set(told)
    assert 'server' not in told and 'pending' not in told


def test_staff_are_told_the_versions_and_the_queue():
    told = _told('sales')
    assert set(told['server']) == {'debug', 'django_version', 'python_version'} and 'count' in told['pending']
