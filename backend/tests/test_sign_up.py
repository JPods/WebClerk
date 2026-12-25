"""Sign-up: a stranger gets an emailed link and nothing else (Bill, 2026-12-25, Q564 and Q625:
"to complete it they must sign in with email verification"). Nobody is signed in, no password is
taken, and the login exists once the link is used. Anyone may sign up and becomes a customer of
their own; more authority is an admin's to grant (Bill, 2026-10-30)."""
import re
import secrets
import uuid

import pytest
from django.core import mail
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.services import invitation
from apps.orgs.models import OrgBase, OrgType
from apps.sync.models import Connection
from apps.sync.services import connections as conns

pytestmark = pytest.mark.django_db
SAME = ('If that address can have an account, a link is on its way to it. '
        'Open the link to choose a password, then sign in.')


@pytest.fixture(autouse=True)
def own_cache(settings):
    settings.CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
                                   'LOCATION': 'test-sign-up'}}
    from django.core.cache import cache
    cache.clear()


@pytest.fixture
def mail_set_up(db):
    conn = Connection(type='api', status='active', name='Outbound mail', config={'channel': 'smtp'})
    conns.set_credentials(conn, {'username': 'mail@example.test', 'password': uuid.uuid4().hex})
    conn.save()
    return conn


def _sign_up(email, **more):
    return APIClient().post('/wcapi/signup/', {'email': email, **more}, format='json')


def _link():
    found = re.search(r'\S+/accept\?c=(\d+)&t=(\S+)', mail.outbox[-1].body)
    return int(found.group(1)), found.group(2)


def test_a_sign_up_signs_nobody_in_and_the_link_makes_the_login(mail_set_up):
    theirs = OrgBase.objects.create(company='zz Acme Sign-up', org_type=OrgType.CUSTOMER)
    typed = secrets.token_urlsafe(16)
    answer = _sign_up('New.Person@example.com', name_first='New', name_last='Person', company='zz Acme Sign-up',
                      password=typed, role='admin', portal_role='rep')
    assert answer.status_code == 202 and answer.json()['message'] == SAME
    assert answer.json()['data'] is None                       # no user, no access token
    assert not answer.cookies                                  # no refresh cookie, no session

    contact = Contact.objects.get(email='new.person@example.com')
    assert contact.role == 'customer'                          # what was asked for is not granted
    assert not invitation.has_login(contact) and not contact.check_password(typed)
    assert contact.customer_id and contact.customer_id != theirs.pk     # never matched by name
    org = OrgBase.objects.get(pk=contact.customer_id)
    assert org.org_type == OrgType.CUSTOMER and org.company == 'zz Acme Sign-up'
    login = lambda word: APIClient().post('/wcapi/login/', {'email': contact.email, 'password': word}, format='json')  # noqa: E731
    assert login(typed).status_code == 401

    assert len(mail.outbox) == 1 and mail.outbox[0].to == ['new.person@example.com']
    contact_id, token = _link()
    assert contact_id == contact.pk
    chosen = secrets.token_urlsafe(16)
    assert APIClient().post('/wcapi/accept/', {'c': contact_id, 't': token, 'password': chosen},
                            format='json').status_code == 200
    signed_in = login(chosen)
    assert signed_in.status_code == 200 and signed_in.json()['data']['user']['roles'] == ['customer']


def test_the_answer_is_the_same_for_an_address_already_known(mail_set_up):
    has_login = Contact.objects.create(email='has@example.com', role='customer')
    has_login.set_password(secrets.token_urlsafe(16))
    has_login.save()
    Contact.objects.create(email='ours@example.com', role='warehouse')            # our own person, no password
    Contact.objects.create(email='gone@example.com', role='customer', is_active=False)
    Contact.objects.create(email='invited@example.com', role='customer')         # a customer's person, no password
    before = Contact.objects.count()
    for email in ('has@example.com', 'HAS@example.com', 'ours@example.com', 'gone@example.com', 'invited@example.com'):
        answer = _sign_up(email, name_first='Changed')
        assert answer.status_code == 202 and answer.json()['message'] == SAME and answer.json()['data'] is None
    assert Contact.objects.count() == before
    assert not Contact.objects.filter(name_first='Changed').exists()    # a stranger rewrites nothing
    assert [m.to for m in mail.outbox] == [['invited@example.com']]     # only who may choose a password


def test_no_mail_connection_says_so_and_makes_nothing():
    contacts, orgs = Contact.objects.count(), OrgBase.objects.count()
    answer = _sign_up('nomail@example.com', name_first='No', name_last='Mail')
    assert answer.status_code == 503
    assert answer.json()['error']['code'] == 'no_mail_connection'
    assert 'cannot send email yet' in answer.json()['message']
    assert (Contact.objects.count(), OrgBase.objects.count()) == (contacts, orgs)
    assert not mail.outbox


def test_not_an_address_is_refused(mail_set_up):
    contacts = Contact.objects.count()
    for typed in ('', 'not an address', 'a@b'):
        assert _sign_up(typed).status_code == 400
    assert Contact.objects.count() == contacts and not mail.outbox


def test_the_same_address_is_not_mailed_without_end(mail_set_up):
    for _ in range(5):
        assert _sign_up('again@example.com').status_code == 202
    assert len(mail.outbox) == 3 and Contact.objects.filter(email='again@example.com').count() == 1


def test_register_is_not_a_second_address_for_it():
    assert APIClient().post('/wcapi/register/', {'email': 'x@example.com'}, format='json').status_code in (401, 404, 405)
    assert not Contact.objects.filter(email='x@example.com').exists()
