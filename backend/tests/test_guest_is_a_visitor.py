"""A guest is a visitor who has not signed in: no login row (Bill, 2026-12-25, Q625). The
Cloudflare sign-in that made 'guest' contacts is removed (S1-012); nothing can turn it back on."""
import importlib
import secrets

import pytest
from django.conf import settings
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.services import access, security_check
from apps.core.services.door import Actor

pytestmark = pytest.mark.django_db


def test_no_cloudflare_sign_in_is_installed_or_can_be_switched_on():
    assert not [m for m in settings.MIDDLEWARE if 'cloudflare' in m.lower()]
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module('common.middleware.cloudflare_auth')
    assert not [name for name in dir(settings) if name.startswith('CF_ACCESS')]


def test_an_access_header_signs_nobody_in_and_makes_no_contact():
    before = Contact.objects.count()
    client = APIClient()
    answer = client.get('/wcapi/me/', HTTP_CF_ACCESS_JWT_ASSERTION=secrets.token_urlsafe(24),
                        HTTP_CF_ACCESS_AUTHENTICATED_USER_EMAIL='visitor@example.com')
    assert answer.status_code == 401
    assert Contact.objects.count() == before and not answer.cookies


def test_guest_is_not_a_role_a_login_can_hold():
    from rest_framework_simplejwt.tokens import RefreshToken
    assert 'guest' not in access.ROLES and 'guest' not in access.LOGIN_ROLES
    assert Actor.anonymous().role is None and Actor.anonymous().user_id is None
    left = Contact.objects.create(email=f'{secrets.token_hex(4)}@example.com', role='guest')
    assert access.own_role(left) is None                       # a row left behind has no role
    token = RefreshToken.for_user(left).access_token
    token['role'] = 'guest'
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')
    assert client.get('/wcapi/me/').status_code == 401         # and its token is refused


def test_the_rows_it_left_are_found_and_removed(capsys):
    assert security_check.check_guest_logins() == []
    left = Contact.objects.create(email=f'{secrets.token_hex(4)}@example.com', role='guest')
    kept = Contact.objects.create(email=f'{secrets.token_hex(4)}@example.com', role='customer')
    assert [f['code'] for f in security_check.check_guest_logins()] == ['guest_login']
    assert 'guest_login' in [f['code'] for f in security_check.check_platform()]

    call_command('remove_guest_logins')                         # lists, deletes nothing
    assert Contact.objects.filter(pk=left.pk).exists()
    call_command('remove_guest_logins', '--apply')
    assert not Contact.objects.filter(pk=left.pk).exists() and Contact.objects.filter(pk=kept.pk).exists()
    assert security_check.check_guest_logins() == []
