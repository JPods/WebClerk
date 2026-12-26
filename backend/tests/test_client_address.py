"""Every rate limit keys on the address the trusted proxy reports, never on a header the caller
writes (S1-002). TRUSTED_PROXY_HOPS says how many proxies of ours are in front; the address is
read that many entries from the end of X-Forwarded-For."""
import secrets

import pytest
from django.test import RequestFactory, override_settings
from rest_framework.test import APIClient

from common.client_address import client_address

VISITOR, OTHER, TYPED = '203.0.113.9', '203.0.113.77', '198.51.100.1'


@pytest.fixture(autouse=True)
def own_cache(settings):
    settings.CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
                                   'LOCATION': 'test-client-address'}}
    from django.core.cache import cache
    cache.clear()
    yield
    cache.clear()


def _hops(n):
    from django.conf import settings
    return override_settings(TRUSTED_PROXY_HOPS=n, REST_FRAMEWORK={**settings.REST_FRAMEWORK, 'NUM_PROXIES': n})


def _request(**meta):
    return RequestFactory().get('/wcapi/health/', **meta)


def test_the_shipped_setting_is_one_proxy_and_the_limits_read_the_same_number():
    from django.conf import settings
    assert settings.TRUSTED_PROXY_HOPS == 1
    assert settings.REST_FRAMEWORK['NUM_PROXIES'] == settings.TRUSTED_PROXY_HOPS


def test_the_address_is_the_one_the_proxy_added_not_what_the_caller_typed():
    with _hops(1):
        assert client_address(_request(HTTP_X_FORWARDED_FOR=VISITOR, REMOTE_ADDR='127.0.0.1')) == VISITOR
        assert client_address(_request(HTTP_X_FORWARDED_FOR=f'{TYPED}, {VISITOR}', REMOTE_ADDR='127.0.0.1')) == VISITOR
        # headers only the caller, or a proxy we do not count, writes
        assert client_address(_request(HTTP_X_FORWARDED_FOR=VISITOR, HTTP_CF_CONNECTING_IP=TYPED,
                                       HTTP_X_REAL_IP=TYPED, REMOTE_ADDR='127.0.0.1')) == VISITOR
    with _hops(2):
        assert client_address(_request(HTTP_X_FORWARDED_FOR=f'{TYPED}, {VISITOR}, 10.0.0.2', REMOTE_ADDR='127.0.0.1')) == VISITOR


def test_with_nothing_in_front_the_header_is_ignored():
    with _hops(0):
        assert client_address(_request(HTTP_X_FORWARDED_FOR=TYPED, HTTP_CF_CONNECTING_IP=TYPED, REMOTE_ADDR=VISITOR)) == VISITOR


def test_no_header_means_the_socket_address():
    with _hops(1):
        assert client_address(_request(REMOTE_ADDR=VISITOR)) == VISITOR


def _sign_in_wrong(forwarded):
    return APIClient().post('/wcapi/login/', {'email': 'nobody@example.com', 'password': secrets.token_urlsafe(8)},
                            format='json', HTTP_X_FORWARDED_FOR=forwarded)


@pytest.mark.django_db
def test_changing_the_header_text_does_not_open_a_new_bucket():
    """Sign-in is limited to 10 a minute per address. A caller who types a different address in
    front each time is still the address the proxy saw."""
    answers = [_sign_in_wrong(f'198.51.100.{n}, {VISITOR}').status_code for n in range(1, 12)]
    assert answers[:10] == [401] * 10 and answers[10] == 429
    assert _sign_in_wrong(f'{TYPED},{VISITOR}').status_code == 429          # spacing changes nothing
    assert _sign_in_wrong(OTHER).status_code == 401                         # another visitor is not held


@pytest.mark.django_db
def test_the_public_limits_use_the_same_address():
    from apps.core.views.inquiry_view import InquiryThrottle
    from apps.docs.views.share_view import SharedLinkThrottle
    request = _request(HTTP_X_FORWARDED_FOR=f'{TYPED}, {VISITOR}', HTTP_CF_CONNECTING_IP=TYPED, REMOTE_ADDR='127.0.0.1')
    for throttle in (InquiryThrottle(), SharedLinkThrottle()):
        assert throttle.get_ident(request) == VISITOR == client_address(request)


def test_the_shipped_nginx_file_reports_only_the_address_it_saw():
    from pathlib import Path
    conf = (Path(__file__).resolve().parents[1] / 'tools/deploy/nginx/webclerk3.conf').read_text()
    lines = [line.strip() for line in conf.splitlines() if not line.strip().startswith('#')]
    assert 'proxy_set_header   X-Forwarded-For   $remote_addr;' in lines
    assert not [line for line in lines if '$proxy_add_x_forwarded_for' in line]


# ── The setting is required, and the direct layouts say 0 (review of fix/w8, change 5) ──

def test_a_server_does_not_start_without_the_setting_and_is_told_what_to_write():
    from common.trusted_proxy import hops_from
    for missing in (None, '', '   '):
        with pytest.raises(RuntimeError) as refused:
            hops_from(missing)
        assert 'TRUSTED_PROXY_HOPS=0' in str(refused.value) and 'TRUSTED_PROXY_HOPS=1' in str(refused.value)
    for wrong in ('-1', 'one', '1.5'):
        with pytest.raises(RuntimeError):
            hops_from(wrong)
    assert [hops_from(t) for t in ('0', '1', ' 2 ')] == [0, 1, 2]


def test_settings_reads_it_with_no_default_outside_a_test_run():
    from pathlib import Path
    from django.conf import settings
    source = (Path(settings.BASE_DIR) / 'webclerk3_api' / 'settings.py').read_text()
    assert "_hops_from(config('TRUSTED_PROXY_HOPS', default='1' if TESTING else ''))" in source
    assert "config('TRUSTED_PROXY_HOPS', default=1" not in source


def test_the_layouts_that_reach_the_server_directly_write_zero():
    """The installer's runserver on 0.0.0.0:8000 and the Docker gunicorn have no proxy of ours in
    front; with 1 there, a caller chose its own address and no sign-in limit held."""
    from pathlib import Path
    from django.conf import settings
    backend = Path(settings.BASE_DIR)
    assert "TRUSTED_PROXY_HOPS=0" in (backend / 'install-webclerk.sh').read_text()
    assert "\nTRUSTED_PROXY_HOPS=0\n" in (backend.parent / 'install.sh').read_text()
    assert "ENV TRUSTED_PROXY_HOPS=0" in (backend / 'Dockerfile').read_text()
    assert (backend / 'docker-compose.yml').read_text().count('TRUSTED_PROXY_HOPS: "0"') == 2
    # the hosted layout: the template says 1 and the service binds gunicorn to this machine only
    assert "\nTRUSTED_PROXY_HOPS=1\n" in (backend / '.env.template').read_text()
    assert '--bind 127.0.0.1:8000' in (backend / 'tools/deploy/systemd/webclerk3-gunicorn.service').read_text()


def test_at_zero_a_changing_header_does_not_escape_the_sign_in_limit(db):
    from django.core.cache import cache
    from rest_framework.test import APIClient
    cache.clear()
    with _hops(0):
        codes = [APIClient().post('/wcapi/login/', {'email': 'nobody@example.com', 'password': 'not-it'},
                                  format='json', HTTP_X_FORWARDED_FOR=f'198.51.100.{n}').status_code
                 for n in range(1, 13)]
    cache.clear()
    assert codes[:10] == [401] * 10 and codes[10:] == [429, 429]
