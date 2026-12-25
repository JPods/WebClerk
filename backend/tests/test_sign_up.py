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
    # who has a login gets the link to choose a new password, once for the two spellings' two
    # askings; who may choose a first one gets the invitation; nobody else is sent anything
    assert sorted(m.to[0] for m in mail.outbox) == ['has@example.com', 'has@example.com', 'invited@example.com']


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
    for n in range(5):                  # from five places, so the visitor's own limit is not what stops it
        assert APIClient().post('/wcapi/signup/', {'email': 'again@example.com'}, format='json',
                                HTTP_X_FORWARDED_FOR=f'192.0.2.{n + 1}').status_code == 202
    assert len(mail.outbox) == 3 and Contact.objects.filter(email='again@example.com').count() == 1


def test_register_is_not_a_second_address_for_it():
    assert APIClient().post('/wcapi/register/', {'email': 'x@example.com'}, format='json').status_code in (401, 404, 405)
    assert not Contact.objects.filter(email='x@example.com').exists()


# ── The answer does not tell whether an address is known (review of fix/w8, changes 1 and 2) ──

@pytest.fixture
def known(db):
    has_login = Contact.objects.create(email='known@example.com', role='customer')
    has_login.set_password(secrets.token_urlsafe(16))
    has_login.save()
    return has_login


@pytest.mark.parametrize('field, value, code', [
    ('name_first', 'n' * 5000, 'too_long'), ('name_last', 'n' * 5000, 'too_long'),
    ('company', 'c' * 5000, 'too_long'), ('title', 't' * 5000, 'too_long'),
    ('company', {'a': 1}, 'not_text'), ('name_first', ['x'], 'not_text'),
])
def test_text_too_long_or_not_text_is_refused_the_same_for_a_known_and_an_unknown_address(
        mail_set_up, known, field, value, code):
    contacts = Contact.objects.count()
    answers = [_sign_up(email, **{field: value}) for email in ('known@example.com', 'stranger@example.com')]
    assert [a.status_code for a in answers] == [400, 400]
    assert answers[0].json() == answers[1].json() and answers[0].json()['error']['code'] == code
    assert Contact.objects.count() == contacts and not mail.outbox


def test_an_over_long_address_is_refused_not_an_error(mail_set_up):
    long_but_valid = 'a' * 60 + '@' + '.'.join(['b' * 60] * 4) + '.example.com'
    answer = _sign_up(long_but_valid)
    assert answer.status_code == 400 and answer.json()['error']['code'] == 'too_long'


def test_the_request_reads_no_contact_and_does_the_work_after_the_answer(mail_set_up, known, monkeypatch):
    """Comparable time: before the answer the request does the same for every address, and none of
    it touches the contacts; the lookup, the records and the mail are handed on."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    from apps.core.views import auth_views  # noqa: F401  (the view imports after_answer when called)
    import common.after_answer
    handed_on = []
    monkeypatch.setattr(common.after_answer, 'after_answer', handed_on.append)
    Contact.objects.create(email='invited@example.com', role='customer')
    seen = {}
    for email in ('known@example.com', 'invited@example.com', 'stranger@example.com'):
        with CaptureQueriesContext(connection) as queries:
            answer = _sign_up(email, name_first='A', name_last='B')
        seen[email] = (answer.status_code, answer.json(), len(queries))
        assert not any(Contact._meta.db_table in q['sql'] for q in queries), email
    assert len(set(map(str, seen.values()))) == 1 and seen['stranger@example.com'][0] == 202
    assert len(handed_on) == 3 and not mail.outbox
    assert not Contact.objects.filter(email='stranger@example.com').exists()
    for work in handed_on:
        work()
    assert Contact.objects.filter(email='stranger@example.com').exists()


def test_work_handed_on_runs_apart_from_the_request():
    import threading
    from common.after_answer import in_a_thread
    go, done = threading.Event(), threading.Event()
    thread = in_a_thread(lambda: (go.wait(5), done.set()))
    assert not done.is_set()            # the caller is back before the work has finished
    go.set()
    thread.join(5)
    assert done.is_set()


def test_one_visitor_address_cannot_mail_strangers_all_day(mail_set_up):
    answers = [_sign_up(f'stranger{n}@example.com') for n in range(invitation.SIGN_UP_PER_VISITOR_PER_DAY + 2)]
    codes = [a.status_code for a in answers]
    assert codes == [202] * invitation.SIGN_UP_PER_VISITOR_PER_DAY + [429, 429]
    assert answers[-1].json()['error']['code'] == 'signup_limit'
    assert len(mail.outbox) == invitation.SIGN_UP_PER_VISITOR_PER_DAY
    assert Contact.objects.filter(email__startswith='stranger').count() == invitation.SIGN_UP_PER_VISITOR_PER_DAY
    # the limit answers a known address just as it answers an unknown one
    Contact.objects.create(email='known-late@example.com', role='customer')
    assert _sign_up('known-late@example.com').json() == answers[-1].json()


@pytest.mark.parametrize('role', ['user', 'customer', 'warehouse'])
def test_who_has_a_login_and_signs_up_gets_the_link_they_were_told_of(mail_set_up, role):
    """Review of fix/w8, owner question 3: a contact with role `user` was told a link was coming
    and was sent none."""
    person = Contact.objects.create(email='already@example.com', role=role)
    old = secrets.token_urlsafe(16)
    person.set_password(old)
    person.save()
    answer = _sign_up('Already@example.com')
    assert answer.status_code == 202 and answer.json()['message'] == SAME
    assert [m.to for m in mail.outbox] == [['already@example.com']]
    assert 'new password' in mail.outbox[0].body
    contact_id, token = _link()
    assert contact_id == person.pk
    person.refresh_from_db()
    assert person.role == role and person.check_password(old)        # nothing changes until the link is used


@pytest.mark.parametrize('role', ['user', 'warehouse'])
def test_who_has_no_login_and_no_portal_role_gets_the_same_answer_and_nothing_else(mail_set_up, role):
    person = Contact.objects.create(email='lead@example.com', role=role)
    answer = _sign_up('lead@example.com', name_first='Changed')
    assert answer.status_code == 202 and answer.json()['message'] == SAME
    person.refresh_from_db()
    assert not mail.outbox and person.role == role and person.name_first != 'Changed'
    assert not invitation.has_login(person)
