"""add_owner: the owner of an installation is a superuser made at the shell (Bill, 2026-12-25,
Q654: "Users need to control their systems as they see fit and setup superusers as they see fit").

The password is typed at a terminal and appears nowhere; --link prints a one-time link instead;
no mail Connection is needed; `createsuperuser` is the same command; nothing in the program calls it."""
import io
import logging
import pathlib
import secrets
from urllib.parse import parse_qs, urlparse

import pytest
from django.core import mail
from django.core.management import call_command, get_commands
from django.core.management.base import CommandError
from rest_framework.test import APIClient

from apps.core.management.commands import add_owner
from apps.core.models import Contact

pytestmark = pytest.mark.django_db
EMAIL = 'pat@example.fake'


@pytest.fixture
def somebody(db):
    """The database is in use: the new-company-or-demo question is not asked."""
    return Contact.objects.create(email='first@example.fake', role='user')


def _terminal(monkeypatch, typed, answers=()):
    """A person at a terminal who types these passwords, and these answers to questions."""
    typed, answers = list(typed), list(answers)
    monkeypatch.setattr(add_owner.sys.stdin, 'isatty', lambda: True, raising=False)
    monkeypatch.setattr(add_owner.getpass, 'getpass', lambda prompt='': typed.pop(0))
    monkeypatch.setattr('builtins.input', lambda prompt='': answers.pop(0))


def _run(command='add_owner', **kw):
    out, err = io.StringIO(), io.StringIO()
    kw = {'email': EMAIL, 'first': 'Pat', 'last': 'Lee', **kw}
    call_command(command, stdout=out, stderr=err, **{k: v for k, v in kw.items() if v is not None})
    return out.getvalue() + err.getvalue()


def test_the_owner_is_a_superuser_who_signs_in_with_the_typed_password(somebody, monkeypatch, caplog):
    chosen = secrets.token_urlsafe(16)
    _terminal(monkeypatch, [chosen, chosen])
    with caplog.at_level(logging.DEBUG):
        said = _run()
    pat = Contact.objects.get(email=EMAIL)
    assert (pat.is_superuser, pat.is_staff, pat.is_active, pat.role) == (True, True, True, 'admin')
    assert (pat.name_first, pat.name_last) == ('Pat', 'Lee')
    assert chosen not in said and chosen not in caplog.text          # not printed, not logged
    assert not mail.outbox                                           # no mail Connection needed
    signed_in = APIClient().post('/wcapi/login/', {'email': EMAIL, 'password': chosen}, format='json')
    assert signed_in.status_code == 200, signed_in.content


def test_two_passwords_that_differ_or_a_weak_one_are_asked_again(somebody, monkeypatch):
    chosen = secrets.token_urlsafe(16)
    _terminal(monkeypatch, [chosen, 'something else', '123', '123', chosen, chosen])
    said = _run()
    assert 'did not match' in said and Contact.objects.get(email=EMAIL).check_password(chosen)


def test_it_asks_name_and_email_when_they_are_not_given(somebody, monkeypatch):
    chosen = secrets.token_urlsafe(16)
    _terminal(monkeypatch, [chosen, chosen], answers=[EMAIL, 'Pat', 'Lee'])
    _run(email=None, first=None, last=None)
    assert Contact.objects.get(email=EMAIL).name_last == 'Lee'


def test_away_from_a_terminal_it_refuses_to_take_a_password(somebody, monkeypatch):
    monkeypatch.setattr(add_owner.sys.stdin, 'isatty', lambda: False, raising=False)
    with pytest.raises(CommandError, match='at a terminal'):
        _run()
    assert not Contact.objects.filter(email=EMAIL).exists()


def test_with_link_it_prints_a_one_time_link_and_types_no_password(somebody, monkeypatch, settings):
    from django.contrib.auth.tokens import default_token_generator
    settings.PORTAL_URL = 'https://name.example.fake'
    monkeypatch.setattr(add_owner.sys.stdin, 'isatty', lambda: False, raising=False)
    said = _run(link=True)
    pat = Contact.objects.get(email=EMAIL)
    assert pat.is_superuser and not pat.has_usable_password()
    (link,) = [line for line in said.splitlines() if line.startswith('https://name.example.fake/accept?')]
    query = parse_qs(urlparse(link).query)
    assert query['c'] == [str(pat.pk)] and default_token_generator.check_token(pat, query['t'][0])


def test_a_live_instance_refuses_a_localhost_link(somebody, settings):
    settings.DEBUG, settings.PORTAL_URL = False, 'http://localhost:5173'
    with pytest.raises(CommandError, match='PORTAL_URL'):
        _run(link=True)


def test_a_person_who_exists_is_made_a_superuser_and_keeps_their_password(somebody, monkeypatch):
    kept = secrets.token_urlsafe(16)
    pat = Contact.objects.create(email=EMAIL, role='sales')
    pat.set_password(kept)
    pat.save()
    _terminal(monkeypatch, [])                                       # no password is asked for
    assert 'keep the password' in _run(email='PAT@example.fake')
    pat.refresh_from_db()
    assert pat.is_superuser and pat.role == 'sales' and pat.check_password(kept)
    assert Contact.objects.filter(email__iexact=EMAIL).count() == 1


def test_an_agent_login_is_not_made_the_owner(somebody, monkeypatch):
    Contact.objects.create(email=EMAIL, role='agent')
    _terminal(monkeypatch, [])
    with pytest.raises(CommandError, match='agent login'):
        _run()
    assert not Contact.objects.get(email=EMAIL).is_superuser


def test_createsuperuser_is_the_same_command(somebody, monkeypatch):
    assert get_commands()['createsuperuser'] == 'apps.core'
    chosen = secrets.token_urlsafe(16)
    _terminal(monkeypatch, [chosen, chosen])
    _run('createsuperuser')
    pat = Contact.objects.get(email=EMAIL)
    assert pat.is_superuser and pat.check_password(chosen) and pat.name_first == 'Pat'


# ── a database with nobody in it: a new company, or the demo data ─────

@pytest.fixture
def loads(monkeypatch):
    ran = []
    real = add_owner.call_command
    monkeypatch.setattr(add_owner, 'call_command',
                        lambda name, *a, **kw: ran.append(name) if name == 'load_demo_data' else real(name, *a, **kw))
    return ran


def test_an_empty_database_asks_and_a_new_company_loads_nothing(monkeypatch, loads, settings):
    Contact.objects.exclude(role='agent').delete()
    settings.DATA_SET_KIND = 'live'
    chosen = secrets.token_urlsafe(16)
    _terminal(monkeypatch, [chosen, chosen], answers=['company'])
    assert 'A new company' in _run() and loads == []
    assert Contact.objects.get(email=EMAIL).is_superuser


def test_an_empty_database_on_a_demo_server_loads_the_demo_data(monkeypatch, loads, settings):
    Contact.objects.exclude(role='agent').delete()
    settings.DATA_SET_KIND = 'demo'
    chosen = secrets.token_urlsafe(16)
    _terminal(monkeypatch, [chosen, chosen], answers=[''])           # Enter takes what install.sh was told
    _run()
    assert loads == ['load_demo_data'] and Contact.objects.get(email=EMAIL).is_superuser


def test_an_answer_that_is_not_what_the_server_was_installed_for_is_refused(monkeypatch, loads, settings):
    Contact.objects.exclude(role='agent').delete()
    settings.DATA_SET_KIND = 'live'
    _terminal(monkeypatch, [])
    with pytest.raises(CommandError, match='DATA_SET_KIND'):
        _run(data='demo')
    assert loads == [] and not Contact.objects.filter(email=EMAIL).exists()


def test_a_database_in_use_is_not_asked(somebody, monkeypatch, loads):
    chosen = secrets.token_urlsafe(16)
    _terminal(monkeypatch, [chosen, chosen])                         # an unexpected question would fail: no answers
    _run()
    assert loads == []


# ── only at the shell ────────────────────────────────────────────────

def test_nothing_in_the_program_runs_it_or_names_who_is_a_superuser():
    root = pathlib.Path(__file__).resolve().parent.parent
    own = {'add_owner.py', 'createsuperuser.py'}
    for folder in ('apps', 'common', 'webclerk3_api'):
        for path in (root / folder).rglob('*.py'):
            if path.name in own or '/tests/' in str(path):
                continue
            text = path.read_text()
            assert "'add_owner'" not in text and '"add_owner"' not in text, path
            assert "'createsuperuser'" not in text and '"createsuperuser"' not in text, path
    assert 'mark_superusers' not in get_commands() and 'add_administrator' not in get_commands()
