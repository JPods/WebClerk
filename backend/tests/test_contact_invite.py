"""contact~invite: an employee sends a customer's person the link to choose a password.

Until 2026-12-04 only placing a unit sent that link, so a customer's own portal person had no
way to get a password.
"""
import re
import secrets
import uuid

import pytest
from django.core import mail
from rest_framework.test import APIClient

from apps.core.models import Contact

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def own_cache(settings):
    settings.CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
                                   'LOCATION': 'test-contact-invite'}}
    from django.core.cache import cache
    cache.clear()


@pytest.fixture(autouse=True)
def mail_set_up(db):
    """contact~invite emails only when the installation has its smtp Connection (Q649)."""
    from apps.sync.models import Connection
    from apps.sync.services import connections as conns
    conn = Connection(type='api', status='active', name='Outbound mail', config={'channel': 'smtp'})
    conns.set_credentials(conn, {'username': 'mail@example.test', 'password': uuid.uuid4().hex})
    conn.save()
    return conn


def _person(role, **fields):
    return Contact.objects.create(email=f'{role}-{uuid.uuid4().hex[:8]}@example.com', role=role, **fields)


def _invite(actor, contact):
    client = APIClient()
    client.force_authenticate(user=actor)
    return client.post(f'/wcapi/contact/{contact.pk}/invite/', {}, format='json')


def test_an_employee_invites_a_customers_person_and_the_link_sets_a_password():
    admin, buyer = _person('admin'), _person('customer')
    sent = _invite(admin, buyer)
    assert sent.status_code == 200, sent.content
    assert sent.json()['data']['result']['sent'] is True
    assert mail.outbox[-1].to == [buyer.email] and 'sign in to your account' in mail.outbox[-1].body
    found = re.search(r'\S+/accept\?c=(\d+)&t=(\S+)', mail.outbox[-1].body)
    chosen = secrets.token_urlsafe(16)
    done = APIClient().post('/wcapi/accept/', {'c': int(found.group(1)), 't': found.group(2),
                                               'password': chosen}, format='json')
    assert done.status_code == 200, done.content
    buyer.refresh_from_db()
    assert buyer.check_password(chosen)


def test_a_contact_with_no_role_that_signs_in_is_not_invited():
    admin, nobody = _person('admin'), _person('user')
    refused = _invite(admin, nobody)
    assert refused.status_code == 409 and 'no_login_role' in str(refused.content)
    assert not mail.outbox


def test_a_contact_with_a_password_is_pointed_to_forgot_password():
    admin, buyer = _person('admin'), _person('customer')
    buyer.set_password(secrets.token_urlsafe(16))
    buyer.save()
    refused = _invite(admin, buyer)
    assert refused.status_code == 409 and 'has_login' in str(refused.content)
    assert not mail.outbox


def test_a_portal_person_invites_no_one():
    buyer, other = _person('customer'), _person('customer')
    refused = _invite(buyer, other)
    assert refused.status_code in (403, 404), refused.content
    assert not mail.outbox


def test_a_fourth_link_in_a_day_is_refused():
    admin, buyer = _person('admin'), _person('customer')
    for _ in range(3):
        assert _invite(admin, buyer).status_code == 200
    assert _invite(admin, buyer).status_code == 429
    assert len(mail.outbox) == 3
