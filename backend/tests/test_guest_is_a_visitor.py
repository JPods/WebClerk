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


def test_the_rows_it_left_are_found_and_removed(capsys, backup_file):
    assert security_check.check_guest_logins() == []
    left = Contact.objects.create(email=f'{secrets.token_hex(4)}@example.com', role='guest')
    kept = Contact.objects.create(email=f'{secrets.token_hex(4)}@example.com', role='customer')
    assert [f['code'] for f in security_check.check_guest_logins()] == ['guest_login']
    assert 'guest_login' in [f['code'] for f in security_check.check_platform()]

    call_command('remove_guest_logins')                         # lists, deletes nothing
    assert Contact.objects.filter(pk=left.pk).exists()
    call_command('remove_guest_logins', '--apply', '--backup', backup_file)
    assert not Contact.objects.filter(pk=left.pk).exists() and Contact.objects.filter(pk=kept.pk).exists()
    assert security_check.check_guest_logins() == []


# ── The command never deletes a person (review of fix/w8, change 3) ──

def _guest(**more):
    return Contact.objects.create(email=f'{secrets.token_hex(4)}@example.com', role='guest', **more)


def _run(*args, capsys):
    call_command('remove_guest_logins', *args)
    return capsys.readouterr().out


def test_a_guest_with_a_password_a_customer_and_an_order_is_kept(capsys, backup_file):
    """Seen failing first: this contact was deleted and its order's contact became empty."""
    from apps.orgs.models import OrgBase, OrgType
    from apps.transactions.models import Order
    org = OrgBase.objects.create(company='zz Guest Keeps', org_type=OrgType.CUSTOMER)
    person = _guest(customer_id=org.pk)
    person.set_password(secrets.token_urlsafe(16))
    person.save()
    order = Order.objects.create(security_level=1, customer_id=org.pk, contact_id=person.pk)
    out = _run('--apply', '--backup', backup_file, capsys=capsys)
    assert Contact.objects.filter(pk=person.pk).exists()
    order.refresh_from_db()
    assert order.contact_id == person.pk
    assert f'KEPT for a person to decide: contact {person.pk}' in out
    assert 'has a usable password' in out and 'belongs to customer_id' in out and 'named on' in out


@pytest.mark.parametrize('what', ['password', 'name', 'org', 'staff', 'order', 'action'])
def test_any_one_thing_attached_keeps_the_contact(capsys, what, backup_file):
    from apps.core.models import Action
    from apps.orgs.models import OrgBase, OrgType
    from apps.transactions.models import Order
    person = _guest()
    if what == 'password':
        person.set_password(secrets.token_urlsafe(16))
    elif what == 'name':
        person.name_last = 'Somebody'
    elif what == 'org':
        person.customer_id = OrgBase.objects.create(company='zz Guest Org', org_type=OrgType.CUSTOMER).pk
    elif what == 'staff':
        person.is_staff = True
    elif what == 'order':
        Order.objects.create(security_level=1, contact_id=person.pk)        # a relation
    elif what == 'action':
        Action.objects.create(action={'en': 'Call back'}, security_level=1, contact_id=person.pk)   # a plain id
    person.save()
    automatic = _guest()
    out = _run('--apply', '--backup', backup_file, capsys=capsys)
    assert Contact.objects.filter(pk=person.pk).exists(), what
    assert not Contact.objects.filter(pk=automatic.pk).exists()     # the one with nothing attached goes
    assert '1 deleted, 1 kept for a person to decide.' in out


def test_without_apply_it_only_lists_and_says_which_it_would_keep(capsys):
    kept = _guest(name_first='Real')
    automatic = _guest()
    automatic.set_unusable_password()                              # as the removed sign-in made them
    automatic.save()
    out = _run(capsys=capsys)
    assert Contact.objects.filter(pk__in=[kept.pk, automatic.pk]).count() == 2
    assert f'would delete contact {automatic.pk}' in out and f'KEPT for a person to decide: contact {kept.pk}' in out
    assert 'none deleted' in out
