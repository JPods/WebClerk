"""HTTP doors that nothing needed are gone (fix seat w1, 2026-12-25; second scrub D1, D2).

A route no screen and no agent calls is a door with no user. Each address below once had a
view of its own; it must no longer reach that view. Addresses that begin ``wcapi/_`` now fall
to the system dispatcher, which knows no such action and says so; the rest fall to the REST
channel or to nothing.
"""
import pytest
from django.urls import Resolver404, resolve
from rest_framework.test import APIClient

from apps.core.models import Contact

pytestmark = pytest.mark.django_db

#: (address, the view class that used to answer it)
REMOVED = [
    ('/wcapi/_sample_data/', 'SampleDataView'),           # D1-01 / D2-01
]


def _view_name(path):
    try:
        match = resolve(path)
    except Resolver404:
        return None
    return getattr(match.func, 'view_class', match.func).__name__


def _client(role):
    user = Contact.objects.create(email=f'{role}-doors@example.com', role=role)
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.mark.parametrize('path,old_view', REMOVED)
def test_a_removed_address_no_longer_reaches_its_old_view(path, old_view):
    assert _view_name(path) != old_view


def test_sample_data_answers_no_one_with_a_file():
    """D1-01: the route joined the caller's ``model`` text into a file path. It is gone, so a
    name that is a real sample file gets the dispatcher's 'unknown action', even for an admin."""
    response = _client('admin').get('/wcapi/_sample_data/', {'model': 'invoice'})
    assert response.status_code == 404
    assert 'lines' not in response.json().get('data', {})
