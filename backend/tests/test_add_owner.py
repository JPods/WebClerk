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
from apps.core.services import data_set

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
    _terminal(monkeypatch, [], answers=[''])                         # asked; Enter means no
    assert 'keep the password' in _run(email='PAT@example.fake')
    pat.refresh_from_db()
    assert pat.is_superuser and pat.role == 'sales' and pat.check_password(kept)
    assert Contact.objects.filter(email__iexact=EMAIL).count() == 1


def _owner_with_a_password():
    known = secrets.token_urlsafe(16)
    pat = Contact.objects.create(email=EMAIL, role='admin', is_superuser=True, is_staff=True, name_first='Pat')
    pat.set_password(known)
    pat.save()
    return pat, known


def test_the_owners_contact_and_email_are_at_the_employees_level_new_or_raised(somebody, monkeypatch):
    """Q752: "set at 4. Employees need to see". One an installation made at 0 is raised by running it again."""
    from apps.communications.models import Email
    from common.levels import EMPLOYEE_LEVEL
    chosen = secrets.token_urlsafe(16)
    _terminal(monkeypatch, [chosen, chosen])
    _run()
    pat = Contact.objects.get(email=EMAIL)
    emails = Email.objects.filter(contact=pat)
    assert emails.exists() and {pat.security_level, *emails.values_list('security_level', flat=True)} == {EMPLOYEE_LEVEL}
    Contact.objects.filter(pk=pat.pk).update(security_level=0)
    emails.update(security_level=0)
    monkeypatch.setattr('builtins.input', lambda prompt='': 'n')
    _run()
    pat.refresh_from_db()
    assert {pat.security_level, *emails.all().values_list('security_level', flat=True)} == {EMPLOYEE_LEVEL}


def test_an_owner_who_forgot_the_password_gets_a_link_to_choose_a_new_one(somebody, monkeypatch, settings, caplog):
    """Review of fix/w9, change 4: with no mail, "Forgot password?" sends nothing, and this command
    answered "They keep the password they have" and stopped."""
    from apps.core.services import invitation
    settings.PORTAL_URL = 'https://name.example.fake'
    pat, forgotten = _owner_with_a_password()
    monkeypatch.setattr(add_owner.sys.stdin, 'isatty', lambda: False, raising=False)
    with caplog.at_level(logging.DEBUG):
        said = _run(link=True)
    (link,) = [line for line in said.splitlines() if line.startswith('https://name.example.fake/accept?')]
    assert 'NEW password' in said and 'old password stops working' in said and 'until the link is used' in said
    for secret in (forgotten, pat.password):                        # neither the password nor its hash
        assert secret not in said and secret not in caplog.text
    pat.refresh_from_db()
    assert pat.check_password(forgotten)                            # nothing is reset until the link is used
    query = parse_qs(urlparse(link).query)
    chosen = secrets.token_urlsafe(16)
    assert invitation.accept(query['c'][0], query['t'][0], chosen) is not None
    pat.refresh_from_db()
    assert pat.check_password(chosen) and not pat.check_password(forgotten)
    assert invitation.accept(query['c'][0], query['t'][0], secrets.token_urlsafe(16)) is None    # one time


def test_at_a_terminal_an_owner_who_has_a_password_may_choose_a_new_one(somebody, monkeypatch):
    pat, forgotten = _owner_with_a_password()
    chosen = secrets.token_urlsafe(16)
    _terminal(monkeypatch, [chosen, chosen], answers=['y'])
    said = _run()
    pat.refresh_from_db()
    assert pat.check_password(chosen) and not pat.check_password(forgotten)
    assert 'Password set' in said and chosen not in said and forgotten not in said


def test_the_commands_this_one_replaced_are_named_nowhere():
    """add_administrator and mark_superusers are gone; a message that names one sends the reader
    to a command that does not exist (list_staff_without_password did)."""
    backend = pathlib.Path(add_owner.__file__).resolve().parents[4]
    this_file = pathlib.Path(__file__).resolve()
    named = [str(path.relative_to(backend)) for top in ('apps', 'common', 'webclerk3_api', 'tests')
             for path in (backend / top).rglob('*.py')
             if path.resolve() != this_file and any(
                 gone in path.read_text(errors='ignore') for gone in ('add_administrator', 'mark_superusers'))]
    assert named == []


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

    def stand_in(name, *a, **kw):
        if name != 'load_demo_data':
            return real(name, *a, **kw)
        data_set.require_disposable(name)           # as the command itself asks first
        ran.append(name)
    monkeypatch.setattr(add_owner, 'call_command', stand_in)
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


def test_the_demo_data_is_marked_demo_in_the_step_that_loads_it(monkeypatch, loads, settings):
    """Browser pass 2026-12-26, defect 5: .env said demo, the company profile said nothing, so a
    new demo install was treated as live until mark_data_set was run by hand."""
    Contact.objects.exclude(role='agent').delete()
    settings.DATA_SET_KIND = 'demo'
    settings.PORTAL_URL, settings.DEBUG = 'http://localhost:5173', True      # as install.sh writes a demo's .env
    assert data_set.database_kind() == '' and not data_set.is_demo()
    _run(link=True, data='demo')
    assert loads == ['load_demo_data']
    assert data_set.database_kind() == 'demo' and data_set.is_demo()


def test_a_new_company_is_not_marked(monkeypatch, loads, settings):
    Contact.objects.exclude(role='agent').delete()
    settings.DATA_SET_KIND = 'live'
    settings.PORTAL_URL = 'https://name.example.com'
    _run(link=True, data='company')
    assert data_set.database_kind() == '' and data_set.data_set_kind() == 'live'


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
