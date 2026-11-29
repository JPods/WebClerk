"""A sign-in lasts 24 hours without use, and the cookie lasts exactly as long as the token
(Bill, 2026-11-29: "our 7 days is my developer being lazy... reduce it to 24 hours")."""
from datetime import timedelta

from django.conf import settings

from apps.core.views import token_cookie


def test_the_refresh_token_lives_24_hours():
    assert settings.SIMPLE_JWT['REFRESH_TOKEN_LIFETIME'] == timedelta(hours=24)


def test_the_cookie_lives_as_long_as_the_token_it_carries():
    assert token_cookie.REFRESH_COOKIE_MAX_AGE == 24 * 60 * 60
    assert token_cookie.REFRESH_COOKIE_MAX_AGE == int(settings.SIMPLE_JWT['REFRESH_TOKEN_LIFETIME'].total_seconds())
