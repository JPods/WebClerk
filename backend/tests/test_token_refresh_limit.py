"""Sign-in renewal has its own limit, 30 a minute per address (Bill, 2026-12-18, Q360)."""
import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db


def test_the_thirty_first_renewal_in_a_minute_is_refused():
    cache.clear()
    client = APIClient()
    codes = [client.post('/wcapi/token_refresh/', {}, format='json').status_code for _ in range(31)]
    cache.clear()
    assert codes[:30] == [401] * 30 and codes[30] == 429
