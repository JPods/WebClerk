"""Logout revokes refresh tokens (security audit M11, Bill 2026-11-29).

Refresh tokens lasted 7 days with no blacklist, so logging out could not stop a stolen one. Now
logout blacklists every outstanding refresh token of that user, and a refresh checks the
blacklist. Refresh does not blacklist the old token: two tabs refreshing at once must both work.
"""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.views.token_cookie import REFRESH_COOKIE_NAME

pytestmark = pytest.mark.django_db


def _user():
    return Contact.objects.create(email='tok@example.com', role='sales')


def _refresh_for(user):
    from rest_framework_simplejwt.tokens import RefreshToken
    token = RefreshToken.for_user(user)
    token['role'] = user.role
    return str(token)


def _refresh(raw):
    client = APIClient()
    client.cookies[REFRESH_COOKIE_NAME] = raw
    return client.post('/wcapi/token_refresh/', {}, format='json')


def test_two_tabs_refreshing_with_the_same_token_both_succeed():
    raw = _refresh_for(_user())
    assert _refresh(raw).status_code == 200
    assert _refresh(raw).status_code == 200


def test_after_logout_no_token_of_that_user_refreshes():
    user = _user()
    stolen_earlier = _refresh_for(user)
    current = _refresh_for(user)
    client = APIClient()
    client.cookies[REFRESH_COOKIE_NAME] = current
    assert client.post('/wcapi/logout/', {}, format='json').status_code == 200
    assert _refresh(current).status_code == 401
    assert _refresh(stolen_earlier).status_code == 401


def test_a_new_login_after_logout_works():
    user = _user()
    raw = _refresh_for(user)
    client = APIClient()
    client.cookies[REFRESH_COOKIE_NAME] = raw
    client.post('/wcapi/logout/', {}, format='json')
    assert _refresh(_refresh_for(user)).status_code == 200


@pytest.mark.parametrize('cookie', [None, 'not-a-token'])
def test_logout_with_no_token_or_a_bad_one_still_succeeds(cookie):
    client = APIClient()
    if cookie:
        client.cookies[REFRESH_COOKIE_NAME] = cookie
    assert client.post('/wcapi/logout/', {}, format='json').status_code == 200


def test_logout_twice_still_succeeds():
    raw = _refresh_for(_user())
    for _ in range(2):
        client = APIClient()
        client.cookies[REFRESH_COOKIE_NAME] = raw
        assert client.post('/wcapi/logout/', {}, format='json').status_code == 200


def test_another_users_tokens_are_untouched():
    mine, theirs = _user(), Contact.objects.create(email='other@example.com', role='sales')
    their_token = _refresh_for(theirs)
    client = APIClient()
    client.cookies[REFRESH_COOKIE_NAME] = _refresh_for(mine)
    client.post('/wcapi/logout/', {}, format='json')
    assert _refresh(their_token).status_code == 200


def test_the_nightly_flush_is_scheduled():
    from django.conf import settings
    entry = settings.CELERY_BEAT_SCHEDULE['flush-expired-tokens-nightly']
    assert entry['task'] == 'apps.support.scheduler.tasks.task_flush_expired_tokens'
    from apps.support.scheduler.tasks import task_flush_expired_tokens
    task_flush_expired_tokens()
