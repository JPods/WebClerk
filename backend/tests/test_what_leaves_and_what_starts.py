"""Error reports name no person (S1-010); the server does not start with its admin door unlocked (S1-028);
one limit per server, not per process, or the check says so (S1-003); HTTPS is Django's redirect alone (S1-009)."""
import pytest

from common import error_reports


def test_sentry_is_sent_no_person_and_few_traces():
    options = error_reports.options()
    assert options['send_default_pii'] is False and options['traces_sample_rate'] <= 0.05


def test_an_admin_door_that_cannot_be_locked_stops_the_start(monkeypatch):
    from django.apps import apps
    from apps.core import admin_door

    def broken():
        raise RuntimeError('no lock')
    monkeypatch.setattr(admin_door, 'install', broken)
    with pytest.raises(RuntimeError, match='no lock'):
        apps.get_app_config('core').ready()


@pytest.mark.django_db
@pytest.mark.parametrize('debug, backend, found', [
    (False, 'django.core.cache.backends.locmem.LocMemCache', True),
    (True, 'django.core.cache.backends.locmem.LocMemCache', False),
    (False, 'django.core.cache.backends.redis.RedisCache', False)])
def test_a_limit_counted_in_each_process_is_a_finding(settings, debug, backend, found):
    from apps.core.services import security_check
    settings.DEBUG, settings.TESTING = debug, False            # the tests themselves always count in memory
    settings.CACHES = {'default': {**settings.CACHES['default'], 'BACKEND': backend, 'LOCATION': 'redis://127.0.0.1:1/0'}}
    assert ('limits_per_worker' in [f['code'] for f in security_check.check_platform()]) is found


def test_one_thing_sends_http_to_https(settings):
    assert not [m for m in settings.MIDDLEWARE if 'https' in m.lower()]
    assert 'django.middleware.security.SecurityMiddleware' in settings.MIDDLEWARE
