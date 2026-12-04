"""set_connection_login: a person types the mail Connection's login; it is never printed, never
read from a pipe, and the other stored keys are kept."""
import io
import secrets

import pytest
from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.sync.models import Connection
from apps.sync.services.connections import credentials, set_credentials

pytestmark = pytest.mark.django_db
CMD = 'apps.sync.management.commands.set_connection_login'


@pytest.fixture
def smtp(db):
    conn = Connection(name='Outbound mail (SMTP)', type='api', status='active', config={
        'channel': 'smtp', 'direction': 'push', 'endpoint': 'smtp.example.test', 'port': 587, 'use_tls': True})
    set_credentials(conn, {'api_key': 'kept'})
    conn.save()
    return conn


def _typed(monkeypatch, username, secret, tty=True):
    monkeypatch.setattr(f'{CMD}.sys.stdin', type('T', (), {'isatty': lambda self: tty})())
    monkeypatch.setattr('builtins.input', lambda prompt='': username)
    monkeypatch.setattr(f'{CMD}.getpass.getpass', lambda prompt='': secret)


def test_typed_login_is_saved_and_not_printed(smtp, monkeypatch):
    secret = secrets.token_urlsafe(12)
    _typed(monkeypatch, 'support@example.test', secret)
    out = io.StringIO()
    call_command('set_connection_login', stdout=out)
    smtp.refresh_from_db()
    kept = credentials(smtp)
    assert kept['username'] == 'support@example.test' and kept['password'] == secret
    assert kept['api_key'] == 'kept'
    assert secret not in out.getvalue()


def test_not_read_from_a_pipe(smtp, monkeypatch):
    _typed(monkeypatch, 'support@example.test', secrets.token_urlsafe(12), tty=False)
    with pytest.raises(CommandError, match='terminal'):
        call_command('set_connection_login', stdout=io.StringIO())
    smtp.refresh_from_db()
    assert credentials(smtp)['username'] == ''


def test_an_empty_answer_saves_nothing(smtp, monkeypatch):
    _typed(monkeypatch, 'support@example.test', '')
    with pytest.raises(CommandError, match='Nothing saved'):
        call_command('set_connection_login', stdout=io.StringIO())
    smtp.refresh_from_db()
    assert credentials(smtp)['username'] == ''


def test_the_test_message_goes_to_the_mailbox(smtp, monkeypatch, settings):
    settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
    _typed(monkeypatch, 'support@example.test', secrets.token_urlsafe(12))
    out = io.StringIO()
    call_command('set_connection_login', '--test', stdout=out)
    assert [m.to for m in mail.outbox] == [['support@example.test']]
    assert 'Sent a test' in out.getvalue()
