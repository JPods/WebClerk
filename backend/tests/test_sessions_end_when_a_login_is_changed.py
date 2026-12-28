"""A session outlived what ended its right to be there (review of fix/gates, must-fix 2): one opened as Athena
by whoever had captured the login still renewed and still cleared a held file after sync_agent_logins had given
the login its password back. A change of a login's address or password by anyone but the person, and every repair
of an agent's login, now ends its sessions: the refresh tokens, and the access tokens made with them."""
import time
from importlib import import_module

import pytest
from django.utils.crypto import get_random_string
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from apps.communications.models import Email
from apps.core.models import Contact
from apps.docs.models import Document
from tests.test_nobody_becomes_an_agent import _as, _person, _row, _sync, agents, shipped_access  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def own_cache(settings):
    """The renewals here are counted apart: a visitor's limit a minute is shared by every test file."""
    settings.CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
                                   'LOCATION': 'test-sessions-end'}}
    from django.core.cache import cache
    cache.clear()


class Session:
    """A signed-in device, its access token made this many seconds ago."""

    def __init__(self, contact, ago=60):
        self.refresh = RefreshToken.for_user(contact)
        self.refresh['role'] = contact.role
        access = self.refresh.access_token
        access['iat'] = int(time.time()) - ago
        self.client = APIClient(HTTP_AUTHORIZATION=f'Bearer {access}')

    def renews(self):
        return APIClient().post('/wcapi/token_refresh/', {'refresh': str(self.refresh)}, format='json').status_code == 200

    def works(self):
        return self.client.get('/wcapi/contact/', {'limit': 1}).status_code == 200

    def open(self):
        state = {self.renews(), self.works()}
        assert len(state) == 1, 'the refresh token and the access token end together'
        return state.pop()


def _login(role='sales'):
    person = _person(role)
    person.set_password(get_random_string(20))
    person.save()
    Email.objects.filter(contact=person).update(security_level=1)
    return person


def _held():
    return Document.objects.create(name='held.png', mime_type='image/png', security_level=1, config={
        'quarantine': {'status': 'sanitized', 'sanitized': True}})


def _clears(session, held):
    return session.client.post(f'/wcapi/document/{held.pk}/clear/', {}, format='json')


def test_a_session_opened_as_athena_before_the_repair_neither_renews_nor_clears(agents, settings):
    athena, held = agents['athena'], _held()
    captured = Contact.objects.get(pk=athena.pk)
    captured.set_password(get_random_string(20))                        # the password a thief chose
    captured.save()
    thief = Session(captured)
    assert thief.open()
    assert 'password' in _sync()
    assert not thief.renews()
    answer = _clears(thief, held)
    assert answer.status_code == 401 and 'session was ended' in answer.content.decode(), answer.content


def test_the_mark_alone_ends_them_and_a_run_that_changes_nothing_does_not(agents):
    _sync()
    Contact.objects.filter(pk=agents['athena'].pk).update(config={})    # made before the mark, its password right
    before = Session(Contact.objects.get(pk=agents['athena'].pk))
    assert 'marked as Athena' in _sync() and not before.open()
    after = Session(Contact.objects.get(pk=agents['athena'].pk), ago=0)
    assert 'repaired' not in _sync() and after.open()


def test_a_second_contact_that_loses_the_mark_is_signed_out(agents):
    _sync()
    other = _person('agent', config={'agent': {'key': 'athena'}})
    session = Session(other)
    assert session.open()
    assert 'mark taken off' in _sync() and not session.open()


def test_the_migration_that_marks_a_login_ends_its_sessions(agents, capsys):
    from django.apps import apps
    forward = import_module('apps.core.migrations.0123_agent_logins_are_marked').mark
    Contact.objects.filter(pk=agents['athena'].pk).update(config={})
    athena, alice = Session(agents['athena']), Session(agents['alice'])
    forward(apps, None)
    assert 'marked 1, already marked 2' in capsys.readouterr().out
    assert not athena.open() and alice.open()


@pytest.mark.parametrize('road', ['contact', 'email row', 'email row deleted', 'password'])
def test_a_login_changed_by_another_is_signed_out(road):
    person, colleague = _login(), Session(_login())
    session, admin = Session(person), _as(_person('admin'))
    assert session.open()
    new = f'new-{person.pk}@example.com'
    if road == 'contact':
        answer = admin.put(f'/wcapi/contact/{person.pk}/', {'email': new}, format='json')
    elif road == 'email row':
        answer = admin.put(f'/wcapi/email/{_row(person).pk}/', {'email': new}, format='json')
    elif road == 'email row deleted':
        answer = admin.delete(f'/wcapi/email/{_row(person).pk}/')
    else:
        answer = admin.put(f'/wcapi/contact/{person.pk}/', {'password': get_random_string(20)}, format='json')
    assert answer.status_code == 200, answer.content
    assert not session.open() and colleague.open()
    assert Session(Contact.objects.get(pk=person.pk), ago=0).open(), 'signing in again works'


def test_the_persons_own_change_and_any_other_change_leave_them_signed_in():
    person = _login()
    session = Session(person)
    path = f'/wcapi/contact/{person.pk}/'
    assert _as(person).put(path, {'email': f'mine-{person.pk}@example.com'}, format='json').status_code == 200
    assert _as(Contact.objects.get(pk=person.pk)).put(path, {'password': get_random_string(20)}, format='json').status_code == 200
    assert _as(_person('admin')).put(path, {'title': 'Lead'}, format='json').status_code == 200
    same = Contact.objects.get(pk=person.pk)
    assert _as(_person('admin')).put(path, {'email': same.email.upper(), 'name_last': 'Lee'}, format='json').status_code == 200
    assert session.open()


def test_signing_out_ends_the_access_token_too():
    person = _login()
    session = Session(person)
    APIClient().post('/wcapi/logout/', {'refresh': str(session.refresh)}, format='json')
    assert not session.open()
    assert Session(Contact.objects.get(pk=person.pk), ago=0).open(), 'signing in again at once works'
