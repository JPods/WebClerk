"""Signing in opens no browser session, and a session never authenticates an API route (Bill,
2026-12-25, Q563; S1-001). The sign-in tokens alone keep a person signed in, so the 24-hour
limit and "logout cancels every device" hold."""
import secrets

import pytest
from django.conf import settings
from django.contrib.sessions.models import Session
from django.test import Client
from rest_framework.test import APIClient

from apps.core.models import Contact
from tests.utils import sign_in

pytestmark = pytest.mark.django_db


def _person(role='admin', **more):
    word = secrets.token_urlsafe(16)
    person = Contact.objects.create(email=f'{secrets.token_hex(4)}@example.com', role=role, **more)
    person.set_password(word)
    person.save()
    return person, word


def test_the_api_has_one_way_to_sign_in():
    assert settings.REST_FRAMEWORK['DEFAULT_AUTHENTICATION_CLASSES'] == ('apps.core.auth.RoleValidatingJWTAuthentication',)
    assert not hasattr(settings, 'WCAPI_JWT_ONLY')                 # no switch: it is always so


def test_signing_in_opens_no_session():
    person, word = _person()
    client = APIClient()
    answer = client.post('/wcapi/login/', {'email': person.email, 'password': word}, format='json')
    assert answer.status_code == 200 and answer.json()['data']['access']
    assert settings.SESSION_COOKIE_NAME not in answer.cookies
    assert Session.objects.count() == 0


@pytest.mark.parametrize('path', ['/wcapi/me/', '/wcapi/contact/', '/wcapi/order/'])
def test_a_session_cookie_alone_is_refused(path):
    person, _word = _person(is_staff=True)
    client = Client()
    client.force_login(person)                                    # a Django session, as the admin opens
    assert settings.SESSION_COOKIE_NAME in client.cookies
    assert client.get(path).status_code == 401
    sign_in(client, person)                                       # the same person, by token
    assert client.get(path).status_code == 200


def test_a_session_cookie_alone_writes_nothing():
    person, _word = _person(is_staff=True)
    client = Client()
    client.force_login(person)
    before = Contact.objects.count()
    assert client.post('/wcapi/contact/', {}, content_type='application/json').status_code == 401
    assert client.post('/wcapi/upload/', {}).status_code == 401
    assert Contact.objects.count() == before


@pytest.mark.parametrize('path', ['/wcapi/_settings_bootstrap/', '/wcapi/_settings_fetch_hq/'])
def test_the_settings_loader_asks_for_a_superusers_token(path):
    # A Setting is a superuser's to write, here as at the save door (bundle door review B9).
    admin, _ = _person(is_staff=True, is_superuser=True)
    clerk, _ = _person(is_staff=True)
    assert Client().post(path, {}, content_type='application/json').status_code == 401
    by_session = Client()
    by_session.force_login(admin)
    assert by_session.post(path, {}, content_type='application/json').status_code == 401
    assert sign_in(Client(), clerk).post(path, {}, content_type='application/json').status_code == 403
    answer = sign_in(Client(), admin).post('/wcapi/_settings_fetch_hq/', {}, content_type='application/json')
    assert answer.status_code == 400                               # let in; the body names no token
