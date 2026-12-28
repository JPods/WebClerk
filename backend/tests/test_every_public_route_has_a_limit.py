"""Every route counts its requests, a plain Django view included (R-015, S1-022): nothing limited the
bundles, the settings health, a logo or what another installation submits."""
import pytest

from apps.core.services import doors, security_check
from common import rate_limit

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _own_counts():
    from django.core.cache import cache
    cache.clear()
    yield
    cache.clear()


def test_no_route_is_without_one():
    assert [r['route'] for r in doors.census() if r['own'] and not r['limited']] == []


def test_a_plain_view_without_one_fails_the_standing_check():
    row = {'route': 'wcapi/x/', 'view': 'apps.x.v', 'module': 'apps.x', 'own': True, 'function': False, 'limited': False}
    assert [f['code'] for f in security_check.check_door_list(rows=[row], door_list=('/wcapi/',))] == ['route_without_a_limit']


def test_an_address_over_the_limit_is_told_to_wait_and_another_is_not(client, monkeypatch):
    monkeypatch.setattr(rate_limit._PerAddress, 'THROTTLE_RATES', {'public_status': '2/minute'})
    ask = lambda address: client.get('/wcapi/_settings_health/', HTTP_X_FORWARDED_FOR=address)  # noqa: E731
    assert [ask('192.0.2.1').status_code for _ in range(3)] == [200, 200, 429]
    refused = ask('192.0.2.1')
    assert int(refused['Retry-After']) > 0 and 'Try again in' in refused.json()['message']
    assert ask('192.0.2.2').status_code == 200


def test_a_scope_nobody_set_a_rate_for_is_refused_when_the_urls_load():
    from django.core.exceptions import ImproperlyConfigured
    with pytest.raises((ImproperlyConfigured, KeyError)):
        rate_limit.rate_limited('no-such-scope')


def test_what_another_installation_posts_still_needs_no_csrf_cookie():
    from django.urls import resolve
    assert resolve('/wcapi/hooks/review/').func.csrf_exempt and resolve('/wcapi/instance/submit/').func.csrf_exempt
