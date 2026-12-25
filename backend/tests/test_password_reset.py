"""A forgotten password: an emailed link, the same one an invitation uses (Bill, 2026-12-01)."""
import re
import secrets

import pytest
from django.core import mail
from rest_framework.test import APIClient

from apps.core.models import Contact

pytestmark = pytest.mark.django_db
SAME = 'If that address has an account, a link is on its way.'


@pytest.fixture(autouse=True)
def own_cache(settings):
    settings.CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
                                   'LOCATION': 'test-password-reset'}}
    from django.core.cache import cache
    cache.clear()


def _person(role='assignee'):
    old = secrets.token_urlsafe(16)
    person = Contact.objects.create(email='pat@example.com', role=role)
    person.set_password(old)
    person.save()
    return person, old


def _ask(email):
    return APIClient().post('/wcapi/reset/', {'email': email}, format='json')


def _link():
    found = re.search(r'\S+/accept\?c=(\d+)&t=(\S+)', mail.outbox[-1].body)
    return int(found.group(1)), found.group(2)


def test_the_link_sets_a_new_password_once_and_ends_old_sessions():
    from rest_framework_simplejwt.tokens import RefreshToken
    from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken
    person, old = _person()
    RefreshToken.for_user(person)
    answer = _ask('PAT@example.com')
    assert answer.status_code == 200 and answer.json()['message'] == SAME
    assert len(mail.outbox) == 1 and mail.outbox[0].to == ['pat@example.com']
    contact_id, token = _link()
    new = secrets.token_urlsafe(16)
    client = APIClient()
    assert client.post('/wcapi/accept/', {'c': contact_id, 't': token, 'password': new}, format='json').status_code == 200
    person.refresh_from_db()
    assert person.check_password(new) and not person.check_password(old)
    assert BlacklistedToken.objects.filter(token__user_id=person.pk).count() == 1
    again = client.post('/wcapi/accept/', {'c': contact_id, 't': token, 'password': secrets.token_urlsafe(16)}, format='json')
    assert again.status_code == 400
    person.refresh_from_db()
    assert person.check_password(new)


def test_the_answer_is_the_same_for_an_address_that_is_no_account():
    Contact.objects.create(email='nologin@example.com', role='user')
    Contact.objects.create(email='gone@example.com', role='customer', is_active=False, password='x')
    for email in ('nobody@example.com', 'nologin@example.com', 'gone@example.com', ''):
        answer = _ask(email)
        assert answer.status_code == 200 and answer.json()['message'] == SAME
    assert not mail.outbox


def test_staff_reset_theirs_the_same_way():
    person, _old = _person(role='warehouse')
    _ask(person.email)
    contact_id, token = _link()
    new = secrets.token_urlsafe(16)
    assert APIClient().post('/wcapi/accept/', {'c': contact_id, 't': token, 'password': new}, format='json').status_code == 200
    person.refresh_from_db()
    assert person.check_password(new) and person.role == 'warehouse'


def test_a_fourth_link_in_a_day_is_not_sent():
    person, _old = _person()
    for _ in range(4):
        assert _ask(person.email).json()['message'] == SAME
    assert len(mail.outbox) == 3


def test_signing_in_writes_last_login_so_an_older_link_dies():
    """Review of fix/w8, change 4: the sign-in route stopped opening a browser session and with it
    stopped writing last_login, which the link's token is made from; an older link stayed good."""
    person, old = _person()
    assert person.last_login is None
    _ask('pat@example.com')
    contact_id, token = _link()
    signed_in = APIClient().post('/wcapi/login/', {'email': 'pat@example.com', 'password': old}, format='json')
    assert signed_in.status_code == 200
    person.refresh_from_db()
    assert person.last_login is not None
    chosen = secrets.token_urlsafe(16)
    refused = APIClient().post('/wcapi/accept/', {'c': contact_id, 't': token, 'password': chosen}, format='json')
    assert refused.status_code == 400
    person.refresh_from_db()
    assert person.check_password(old) and not person.check_password(chosen)


def test_a_wrong_password_writes_no_last_login():
    person, _old = _person()
    wrong = APIClient().post('/wcapi/login/', {'email': 'pat@example.com', 'password': secrets.token_urlsafe(16)}, format='json')
    assert wrong.status_code == 401
    person.refresh_from_db()
    assert person.last_login is None
