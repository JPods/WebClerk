"""The keys kept on Connections are encrypted in the database, opened only where they are used, and one
is shown only to a superuser, with a Log row (Bill, 2026-12-26, Q582 and Q723). Every key here is made up and
new each run; no test reaches a service."""
import importlib
import io
import json
import secrets
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet
from django.apps import apps
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection as db, router
from django.test import Client, RequestFactory
from rest_framework.test import APIClient

from apps.core.models import Setting
from apps.core.models.log import Log
from apps.core.services import access
from apps.sync.models import Bundle, Connection
from tests import command_roles
from tests.command_roles import shipped_access  # noqa: F401

pytestmark = pytest.mark.django_db
SMTP = {'channel': 'smtp', 'endpoint': 'smtp.example.test', 'port': 587, 'use_tls': True}


@pytest.fixture(autouse=True)
def _fresh_counts():
    cache.clear()
    yield
    cache.clear()


def made_up():
    return secrets.token_urlsafe(30)


def connection(config=None, **keys):
    from apps.sync.services.connections import set_credentials
    conn = Connection(name='Partner', type='api', status='active', config=config or {})
    if keys:
        set_credentials(conn, keys)
    conn.save()
    return conn


def table_text() -> str:
    """The table as Postgres holds it, and so as a backup does."""
    with db.cursor() as cur:
        cur.execute('select c::text from connections c')
        return '\n'.join(r[0] for r in cur.fetchall())


def opened(conn):
    from apps.sync.services.connections import credentials
    return credentials(Connection.objects.get(pk=conn.pk))


def owner():
    return command_roles.login('admin', is_superuser=True)


# ── every writer ────────────────────────────────────────────────────────

def _by_service(value):
    return connection(client_secret=value), 'client_secret'


def _by_sync_key(value):
    conn = connection()
    conn.set_sync_key(value)
    conn.save()
    return conn, 'sync_key'


def _by_screen(value):
    conn = connection(SMTP)
    command_roles.result(command_roles.run(owner()[1], 'connection', conn.pk, 'keep_keys', {'keys': {'password': value}}))
    return conn, 'password'


def _by_setup_page(value):
    conn = connection()
    Connection.objects.filter(pk=conn.pk).update(ida='wchq-conn-upstream')
    command_roles.result(command_roles.run(owner()[1], 'connection', conn.pk, 'athena_token', {'token': value}))
    return conn, 'athena_token'


def _by_sync_setup(value):
    call_command('sync_setup', 'connect', name='zz-pair', endpoint='https://p.example.test/r/', key=value, stdout=io.StringIO())
    return Connection.objects.get(name='zz-pair'), 'sync_key'


def _by_trading_partner(value):
    call_command('seed_trading_partner', key=value, stdout=io.StringIO())
    return Connection.objects.get(name__startswith='Trading Partner', config__direction='push'), 'sync_key'


def _by_google(value):
    from apps.sync.services import google_calendar
    conn = connection()
    google_calendar._store_tokens(conn, {'token': 'short', 'refresh_token': value, 'client_secret': 'not kept'})
    return conn, 'refresh_token'


def _by_login_command(value, monkeypatch):
    conn, cmd = connection(SMTP), 'apps.sync.management.commands.set_connection_login'
    monkeypatch.setattr(f'{cmd}.sys.stdin', SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr('builtins.input', lambda prompt='': 'someone')
    monkeypatch.setattr(f'{cmd}.getpass.getpass', lambda prompt='': value)
    call_command('set_connection_login', id=conn.pk, stdout=io.StringIO())
    return conn, 'password'


def _by_move_keys(value, monkeypatch):
    cmd = 'apps.core.management.commands.move_keys_to_connections'
    monkeypatch.setattr(f'{cmd}.read_env', dict)
    monkeypatch.setattr(f'{cmd}.set_env', lambda updates: None)
    monkeypatch.setattr(f'{cmd}.remove_env', lambda keys: None)
    conn = connection()
    Connection.objects.filter(pk=conn.pk).update(config={'credentials': {'api_key': value}})
    call_command('move_keys_to_connections', stdout=io.StringIO())
    return conn, 'api_key'


WRITERS = [_by_service, _by_sync_key, _by_screen, _by_setup_page, _by_sync_setup, _by_trading_partner, _by_google,
           _by_login_command, _by_move_keys]


@pytest.mark.parametrize('write', WRITERS, ids=lambda w: w.__name__[4:])
def test_no_writer_leaves_a_readable_key_in_the_table(write, monkeypatch):
    value = secrets.token_hex(32)
    conn, name = write(value, monkeypatch) if write in (_by_login_command, _by_move_keys) else write(value)
    assert value not in table_text()
    assert opened(conn)[name] == value


def test_the_self_connections_key_is_not_readable():
    call_command('seed_self_connection', stdout=io.StringIO())
    conn = Connection.objects.get(ida='self-connection')
    assert len(conn.sync_key) >= 32 and conn.sync_key not in table_text()


@pytest.mark.parametrize('held', [{'credentials': {'api_key': 'readable'}}, {'athena_token': 'readable'}, 'readable'])
def test_a_save_of_a_readable_key_is_refused_without_repeating_it(held):
    with pytest.raises(ValidationError) as refused:
        Connection.objects.create(name='Partner', type='api', encryption=held)
    assert 'readable' not in str(refused.value)


def test_a_value_moved_to_another_connection_or_name_does_not_open():
    from apps.sync.services.connection_keys import KeysUnavailable
    theirs, ours = connection(client_secret=made_up()), connection()
    kept = theirs.encryption['credentials']['client_secret']
    for encryption in ({'credentials': {'client_secret': kept}}, ):
        Connection.objects.filter(pk=ours.pk).update(encryption=encryption)
        with pytest.raises(KeysUnavailable):
            opened(ours)
    Connection.objects.filter(pk=theirs.pk).update(encryption={'credentials': {'account_number': kept}})
    with pytest.raises(KeysUnavailable):
        opened(theirs)


# ── every reader makes its call with the right value ────────────────────

def test_mail_signs_in_with_it():
    from common.mail_backend import ConnectionEmailBackend
    value = made_up()
    connection(SMTP, username='someone', password=value)
    backend = ConnectionEmailBackend()
    backend._configure()
    assert (backend.username, backend.password, backend.host) == ('someone', value, 'smtp.example.test')


def test_claude_is_sent_it(monkeypatch):
    from apps.sync.services import claude_api
    value, sent = made_up(), []
    connection({'channel': 'claude_api'}, api_key=value)

    def answer(api_key, body):
        sent.append(api_key)
        raise claude_api.ClaudeError('stop here')
    monkeypatch.setattr(claude_api, '_post', answer)
    with pytest.raises(claude_api.ClaudeError):
        claude_api.ask(purpose='zz', messages=[{'role': 'user', 'content': 'hi'}])
    assert sent == [value]


def test_the_card_gateway_is_built_with_all_three():
    from apps.transactions.services.cash.spreedly_gateway import SpreedlyService
    keys = {'client_id': made_up(), 'client_secret': made_up(), 'token': made_up()}
    conn = connection(**keys)
    Setting.objects.filter(purpose='wc:cash_gateway').delete()
    Setting.authorized_create(purpose='wc:cash_gateway', name='Gateway', config={
        'gateway': [{'name': 'zz', 'type': 'spreedly', 'connection_id': conn.pk}]})
    service = SpreedlyService.from_gateway()
    assert (service.env_key, service.access_secret, service.gateway_token) == tuple(keys.values())


def test_the_google_address_check_sends_it_in_a_header_and_not_in_the_address(monkeypatch):
    import urllib.request
    from apps.core.services import format_address
    value, asked = made_up(), []

    def urlopen(request, timeout):
        asked.append(request)
        raise OSError('stop here')
    monkeypatch.setattr(urllib.request, 'urlopen', urlopen)
    format_address._validate_google({'address1': 'a', 'city': 'c', 'state': 's', 'zip': 'z'}, value, 'US', True)
    assert value not in asked[0].full_url and value in dict(asked[0].header_items()).values()


@pytest.mark.parametrize('fails', ['no answer', 'refused', 'not JSON'])
def test_the_gateways_token_is_in_no_error_and_no_log(monkeypatch, caplog, fails):
    import requests
    from apps.transactions.services.cash import spreedly_gateway as sg
    token, secret = made_up(), made_up()

    def request(method, url, **kw):
        assert token in url
        if fails == 'no answer':
            raise requests.ConnectionError(f'Max retries exceeded with url: {url}')
        answer = requests.Response()
        answer.status_code = 422
        answer._content = json.dumps({'errors': [{'message': f'no {url}'}]}).encode() if fails == 'refused' else url.encode()
        return answer
    monkeypatch.setattr(sg.requests, 'request', request)
    with pytest.raises((sg.SpreedlyError, sg.GatewayUnanswered)) as raised:
        sg.SpreedlyService('env', secret, token).purchase('pm', 100)
    import traceback
    whole = ''.join(traceback.format_exception(raised.value)) + caplog.text
    assert 'purchase' in caplog.text and token not in whole and secret not in whole


def test_a_void_with_no_answer_is_not_followed_by_a_credit(monkeypatch):
    import requests
    from apps.transactions.services.cash import spreedly_gateway as sg
    asked = []

    def request(method, url, **kw):
        asked.append(url)
        raise requests.Timeout('slow')
    monkeypatch.setattr(sg.requests, 'request', request)
    with pytest.raises(sg.GatewayUnanswered):
        sg.SpreedlyService('env', 'secret', 'token').refund('txn', 100, full=True)
    assert len(asked) == 1


def test_the_address_check_is_sent_it(monkeypatch):
    from apps.core.services import format_address
    value, sent = made_up(), []
    connection({'channel': 'address_validation', 'provider': 'google'}, api_key=value)
    monkeypatch.setattr(format_address, '_validate_google', lambda result, key, cc, fix: sent.append(key) or result)
    format_address._external_validate({}, 'US')
    assert sent == [value]


def test_with_a_bad_key_the_address_check_says_it_did_not_run(bad_key):
    from apps.core.services import format_address
    connection({'channel': 'address_validation', 'provider': 'google'}, api_key=made_up())
    bad_key()
    said = format_address._external_validate({}, 'US')['validation_result']
    assert said == {'error': 'The address check is not available.'}


def test_the_agent_bus_is_opened_with_it(monkeypatch):
    import psycopg2
    from apps.sync.services.connections import connect_agent_bus
    value, sent = made_up(), []
    connection({'channel': 'agent_bus', 'endpoint': 'postgresql://zz@localhost/zz'}, password=value)
    monkeypatch.setattr(psycopg2, 'connect', lambda dsn, **kw: sent.append(kw))
    connect_agent_bus()
    assert sent == [{'password': value}]


def test_a_bundle_goes_out_with_it_and_comes_in_by_it(monkeypatch):
    from apps.core.models.pending import BUNDLE_OUT_PURPOSE, Pending
    from apps.sync.services import bundle_send
    from apps.sync.services.bundle_crypto import decrypt_payload
    value, sent = made_up(), []
    conn = connection({'endpoint': 'https://p.example.test/r/'}, sync_key=value)

    def post(url, json, headers, **kw):
        sent.append((headers['X-Sync-Key'], json))
        return SimpleNamespace(status_code=200, headers={'content-type': 'application/json'}, json=lambda: {'ack': True})
    monkeypatch.setattr(bundle_send.requests, 'post', post)
    pending = Pending.objects.create(purpose=BUNDLE_OUT_PURPOSE, config={'connection_id': conn.pk, 'payload': {'a': 1}})
    assert bundle_send.handle_bundle_out(pending) is True
    key, body = sent[0]
    assert key == value and decrypt_payload(body['encrypted_payload'], value) == {'a': 1}
    answer = Client().post('/wcapi/sync/receive/', json.dumps({'encrypted_payload': body['encrypted_payload']}),
                           content_type='application/json', HTTP_X_SYNC_KEY=value)
    assert answer.status_code == 200, answer.content
    assert Bundle.objects.filter(connection=conn, direction='pull').count() == 1
    wrong = Client().post('/wcapi/sync/receive/', '{}', content_type='application/json', HTTP_X_SYNC_KEY=made_up())
    assert wrong.status_code == 403


def test_the_wchq_token_is_compared_and_sent(monkeypatch):
    import httpx
    from apps.sync.services import episode_bundle
    from apps.sync.services.athena_auth import validate_athena
    value, sent = secrets.token_hex(32), []
    conn = connection({'endpoint': 'https://p.example.test'}, athena_token=value, sync_key=made_up())
    assert validate_athena(RequestFactory().post('/', HTTP_AUTHORIZATION=f'Athena {value}'))[0].pk == conn.pk
    assert validate_athena(RequestFactory().post('/', HTTP_AUTHORIZATION='Athena other'))[1].status_code == 403

    def get(self, url, headers, params):
        sent.append(headers['Authorization'])
        raise httpx.ConnectError('stop here')
    monkeypatch.setattr(httpx.Client, 'get', get)
    with pytest.raises(ConnectionError):
        episode_bundle.harvest_episodes(conn)
    assert sent == [f'Athena {value}']


# ── the encryption key missing or wrong ─────────────────────────────────

@pytest.fixture(params=['missing', 'malformed', 'another'])
def bad_key(request, settings):
    """Called once something is kept: the server then runs without the key it was kept with."""
    def spoil():
        settings.CONNECTION_KEYS_KEY = {'missing': '', 'malformed': 'abc', 'another': Fernet.generate_key().decode()}[request.param]
    return spoil


def test_a_bad_key_is_said_at_start_and_at_each_use(bad_key):
    from apps.sync.checks import connection_keys_open
    from apps.sync.services.connection_keys import KeysUnavailable
    value = made_up()
    conn = connection(client_secret=value, sync_key=value)
    assert connection_keys_open(None) == []
    bad_key()
    said = connection_keys_open(None)
    assert said and all('CONNECTION_KEYS_KEY' in w.msg and value not in w.msg for w in said)
    with pytest.raises(KeysUnavailable, match='CONNECTION_KEYS_KEY'):
        opened(conn)


def test_a_server_under_gunicorn_says_it_in_its_log(bad_key, caplog, monkeypatch):
    from apps.sync import checks
    monkeypatch.setattr(db, 'close', lambda: None)      # the test's own connection
    connection(client_secret=made_up())
    bad_key()
    checks.say_at_start()
    assert 'CONNECTION_KEYS_KEY' in caplog.text and 'sync.W002' in caplog.text
    from pathlib import Path
    from django.conf import settings
    for entry in ('wsgi.py', 'asgi.py'):
        assert 'say_at_start' in (Path(settings.BASE_DIR) / 'webclerk3_api' / entry).read_text()


def test_with_a_bad_key_a_partner_is_not_told_its_key_is_wrong(bad_key):
    from apps.sync.services.athena_auth import validate_athena
    value = made_up()
    connection(sync_key=value, athena_token=value)
    bad_key()
    answer = Client().post('/wcapi/sync/receive/', '{}', content_type='application/json', HTTP_X_SYNC_KEY=value)
    assert answer.status_code == 503 and 'CONNECTION_KEYS_KEY' not in answer.content.decode()
    assert validate_athena(RequestFactory().post('/', HTTP_AUTHORIZATION=f'Athena {value}'))[1].status_code == 503


def test_with_a_bad_key_a_superuser_is_told_what_to_set(bad_key):
    conn = connection(SMTP, password=made_up())
    bad_key()
    answer = command_roles.run(owner()[1], 'connection', conn.pk, 'reveal_key', {'key': 'password'})
    assert answer.status_code == 503 and 'CONNECTION_KEYS_KEY' in answer.json()['message']


def test_without_a_key_nothing_is_kept(settings):
    conn = connection(SMTP)
    settings.CONNECTION_KEYS_KEY = ''
    value = made_up()
    answer = command_roles.run(owner()[1], 'connection', conn.pk, 'keep_keys', {'keys': {'password': value}})
    assert answer.status_code == 503 and 'CONNECTION_KEYS_KEY' in answer.json()['message']
    assert value not in table_text()


# ── the migration ───────────────────────────────────────────────────────

def _migrate():
    importlib.import_module('apps.sync.migrations.0017_encrypt_connection_keys').encrypt(apps, None)


def _as_it_was(encryption=None, config=None, **kw):
    conn = Connection.objects.create(name='Old', type=kw.pop('type', 'api'), status='active')
    Connection.objects.filter(pk=conn.pk).update(encryption=encryption, config=config or {}, **kw)
    return conn


def test_the_migration_encrypts_every_readable_key_and_twice_is_once():
    from apps.sync.services import connection_keys as ck
    values = {n: made_up() for n in ('client_id', 'password', 'sync_key')}
    token, loose, issued = made_up(), made_up(), secrets.token_hex(32)
    old = _as_it_was({'credentials': {**values, 'api_key': ''}, 'athena_token': token, 'dt_registered': 'then'})
    left = _as_it_was(None, {'credentials': {'api_key': loose}, 'endpoint': 'e'})
    theirs = _as_it_was(None, {'athena_token': issued, 'subscribed': True}, type='wchq-installation')
    empty = _as_it_was({'credentials': {'client_id': ''}})
    bare = _as_it_was(None, uuid=None)
    _migrate()
    text = table_text()
    assert not [v for v in (*values.values(), token, loose, issued) if v in text]
    kept = opened(old)
    assert {n: kept[n] for n in values} == values and kept['athena_token'] == token and kept['api_key'] == ''
    old.refresh_from_db(); left.refresh_from_db(); theirs.refresh_from_db(); empty.refresh_from_db(); bare.refresh_from_db()
    assert old.encryption['dt_registered'] == 'then'
    assert opened(left)['api_key'] == loose and left.config == {'endpoint': 'e'}
    assert theirs.encryption[ck.REGISTRATION] == ck.token_hash(issued) and theirs.config == {'subscribed': True}
    assert ck.names_set(empty) == [] and bare.encryption is None and bare.uuid
    before = list(Connection.objects.order_by('pk').values())
    _migrate()
    assert list(Connection.objects.order_by('pk').values()) == before


@pytest.mark.parametrize('held', [
    {'credentials': {'no_such_name': 'x'}}, {'credentials': {'password': 7}}, {'credentials': 'x'}, 'x', {'other': 'x'}],
    ids=['unknown name', 'not text', 'not an object', 'text', 'unknown part'])
def test_the_migration_stops_on_a_row_it_cannot_place_and_changes_nothing(held):
    value = made_up()
    good, bad = _as_it_was({'credentials': {'password': value}}), _as_it_was(held)
    with pytest.raises(RuntimeError, match=f'Connection {bad.pk} ') as stopped:
        _migrate()
    assert value not in str(stopped.value) and f'Connection {good.pk} ' not in str(stopped.value)
    good.refresh_from_db()
    assert good.encryption == {'credentials': {'password': value}}
    call_command('connection_keys', 'clear', id=[bad.pk], stdout=io.StringIO())
    _migrate()
    assert opened(good)['password'] == value


def test_keys_it_cannot_place_in_config_stop_it_and_clear_removes_them():
    bad = _as_it_was(None, {'credentials': {'no_such_name': 'x'}, 'endpoint': 'e'})
    with pytest.raises(RuntimeError, match=f'Connection {bad.pk} '):
        _migrate()
    call_command('connection_keys', 'clear', id=[bad.pk], stdout=io.StringIO())
    _migrate()
    bad.refresh_from_db()
    assert bad.config == {'endpoint': 'e'}


def test_the_key_in_use_wins_over_another_in_config_and_the_migration_says_so(capsys):
    used, other = made_up(), made_up()
    conn = _as_it_was({'credentials': {'password': used}}, {'credentials': {'password': other}})
    _migrate()
    said = capsys.readouterr().out
    assert opened(conn)['password'] == used and other not in table_text()
    assert f'Connection {conn.pk} ' in said and 'another password' in said and other not in said and used not in said


@pytest.mark.parametrize('column, leaf, name', [
    ('config', {'api_key': '@'}, 'api_key'), ('config', {'a': [{'clientSecret': '@'}]}, 'client_secret'),
    ('config', {'tokens': {'refresh_token': '@', 'token_uri': 'https://a.invalid/t'}}, 'refresh_token'),
    ('config', {'tokens': {'token': '@'}}, 'token'), ('metadata', {'old': {'password': '@'}}, 'password')])
def test_the_migration_moves_what_is_plainly_a_key_from_any_depth(column, leaf, name):
    value = made_up()
    conn = _as_it_was()
    held = json.loads(json.dumps(leaf).replace('@', value))
    Connection.objects.filter(pk=conn.pk).update(**{column: held})
    _migrate()
    assert opened(conn)[name] == value and value not in table_text()
    assert 'Every key opens' in _run('check')


#: '@' stands for a value made up in the test.
DOUBTFUL = [
    ('config', {'gateway': {'token': '@'}}), ('config', {'match_key': '@'}), ('config', {'password': 7}),
    ('config', {'endpoint': 'postgresql://zz:' + '@' + '%40localhost/zz'}), ('rules', {'x': {'secret': '@'}}),
    ('scripts', [{'authToken': '@'}]), ('config', {'key': '@'}),
    ('config', {'url': 'https://a.invalid/x?page=1&apiKey=@'})]


@pytest.mark.parametrize('column, held', DOUBTFUL)
def test_what_may_be_a_key_stops_the_migration_check_and_start_until_a_person_says(column, held):
    from apps.sync.checks import connection_keys_open
    from apps.sync.services import connection_keys as ck
    held = json.loads(json.dumps(held).replace('@', secrets.token_hex(12)).replace('%40', '@'))
    conn = _as_it_was()
    Connection.objects.filter(pk=conn.pk).update(**{column: held})
    [path] = ck.readable_keys(Connection.objects.get(pk=conn.pk))
    path = '.'.join(path)
    with pytest.raises(RuntimeError, match=f'Connection {conn.pk} ') as stopped:
        _migrate()
    assert path in str(stopped.value) and 'settle' in str(stopped.value)
    with pytest.raises(CommandError, match='looks like a key'):
        _run('check')
    assert [w for w in connection_keys_open(None) if path in w.msg]
    _run('settle', id=[conn.pk], path=path, not_a_key=True)
    _migrate()
    assert 'Every key opens' in _run('check') and connection_keys_open(None) == []


def test_two_different_values_for_one_key_stop_it():
    conn = _as_it_was({'credentials': {'password': made_up()}}, {'old': {'password': made_up()}})
    with pytest.raises(RuntimeError, match='config.old.password'):
        _migrate()
    _run('settle', id=[conn.pk], path='config.old.password', remove=True)
    _migrate()
    conn.refresh_from_db()
    assert conn.config == {'old': {}}


def test_settle_encrypts_one_under_the_name_a_person_gives():
    value = made_up()
    conn = _as_it_was({'credentials': {'client_id': 'readable-yet'}}, {'gateway': {'token': value}})
    said = _run('settle', id=[conn.pk], path='config.gateway.token', as_name='token')
    _migrate()
    assert opened(conn)['token'] == value and opened(conn)['client_id'] == 'readable-yet'
    assert value not in table_text() and value not in said
    assert Log.objects.filter(action='connection_key_settled', record_id=conn.pk).count() == 1
    for wrong in ({}, {'as_name': 'token', 'remove': True}, {'as_name': 'nonsense'}):
        with pytest.raises(CommandError):
            _run('settle', id=[conn.pk], path='config.gateway.token', **wrong)


def test_no_connection_we_ship_looks_as_if_it_holds_a_key():
    from apps.sync.services import connection_keys as ck
    call_command('seed_connections', verbosity=0, stdout=io.StringIO())
    call_command('seed_trading_partner', stdout=io.StringIO())
    call_command('seed_self_connection', stdout=io.StringIO())
    assert Connection.objects.count() > 10
    assert {c.name: ck.readable_keys(c) for c in Connection.objects.all() if ck.readable_keys(c)} == {}


def test_the_migration_stops_without_a_key(settings):
    from apps.sync.services.connection_keys import KeysUnavailable
    settings.CONNECTION_KEYS_KEY = ''
    with pytest.raises(KeysUnavailable, match='CONNECTION_KEYS_KEY is not set'):
        _migrate()


def test_the_migration_stops_when_what_is_encrypted_was_saved_with_another_key(settings):
    conn = connection(password=made_up())
    settings.CONNECTION_KEYS_KEY = Fernet.generate_key().decode()
    with pytest.raises(RuntimeError, match=f'Connection {conn.pk} '):
        _migrate()


# ── a token WC_HQ issued ────────────────────────────────────────────────

def test_wchq_keeps_the_hash_of_a_token_it_issues_and_takes_the_token(monkeypatch):
    from apps.core.views import register_installation_view as view
    from apps.sync.services import connection_keys as ck
    monkeypatch.setattr(view, 'IS_HQ', True)
    issued = 'aplainword'                    # what registration issues is refused by the secret guard in a test's body
    monkeypatch.setattr(view, '_generate_athena_token', lambda installation: issued)
    body = {'installation_id': 'zz-install-1', 'contact': {'name_first': 'Zz', 'email': 'zz@example.test'}, 'company': {'name': 'Zz'}}
    made = Client().post('/wcapi/register-installation/', json.dumps(body), content_type='application/json')
    conn = Connection.objects.get(pk=made.json()['data']['connection_id'])
    assert issued not in table_text() and conn.encryption == {ck.REGISTRATION: ck.token_hash(issued)}

    def subscribe(token):
        return Client().post('/wcapi/register-installation/subscribe/', json.dumps({'athena_token': token, 'subscribed': True}),
                             content_type='application/json').status_code
    assert (subscribe(issued), subscribe('anotherword')) == (200, 401)


# ── reveal ──────────────────────────────────────────────────────────────

def _reveal(client, conn, key='password'):
    return command_roles.run(client, 'connection', conn.pk, 'reveal_key', {'key': key})


def test_a_superuser_is_shown_one_key_and_the_log_says_so(shipped_access):
    value, other = made_up(), made_up()
    conn = connection(SMTP, password=value, api_key=other)
    boss, client = owner()
    answer = _reveal(client, conn)
    assert command_roles.result(answer) == {'key': 'password', 'value': value}
    assert 'no-store' in answer['Cache-Control'] and other not in answer.content.decode()
    row = Log.objects.get(action='connection_key_revealed')
    assert (row.purpose, row.user_id, row.model_name, row.record_id) == ('audit', boss.pk, 'connection', conn.pk)
    assert row.config['details']['key'] == 'password' and row.dt_created > 1_700_000_000_000
    held = [f'{m._meta.label}.{column}' for m in apps.get_models() if m._meta.managed and not m._meta.proxy
            and router.db_for_read(m) in (None, 'default') for r in m._base_manager.values() for column, v in r.items() if value in str(v)]
    assert held == []


@pytest.mark.parametrize('role', [r for r in access.ROLES if r != 'superuser'])
def test_no_other_role_is_shown_one(shipped_access, role):
    value = made_up()
    conn = connection(SMTP, password=value)
    Connection.objects.filter(pk=conn.pk).update(security_level=1)
    answer = _reveal(command_roles.login(role)[1], conn)
    assert answer.status_code == 403 and value not in answer.content.decode()
    assert not Log.objects.filter(action='connection_key_revealed').exists()


def test_an_agent_ticked_superuser_an_act_as_and_a_visitor_are_not_shown_one(shipped_access):
    conn = connection(SMTP, password=made_up())
    agent, client = command_roles.login('agent', is_superuser=True)
    assert _reveal(client, conn).status_code == 403
    plain = command_roles.login('agent')[1]
    from rest_framework_simplejwt.tokens import RefreshToken
    signed = APIClient()
    signed.credentials(HTTP_AUTHORIZATION=f'Bearer {RefreshToken.for_user(agent).access_token}', HTTP_X_WC_ACT_AS='admin')
    assert _reveal(signed, conn).status_code in (401, 403)
    assert _reveal(plain, conn).status_code == 403
    assert _reveal(APIClient(), conn).status_code == 401


def test_no_other_kind_of_caller_is_shown_one(shipped_access):
    from apps.core.services.door import Actor, Refused
    from apps.core.services.verbs import run_command
    key = made_up()
    conn = connection(SMTP, password=made_up(), sync_key=key)
    boss = owner()[0]
    agent = command_roles.login('agent')[0]
    for actor in (Actor.for_connection(conn), Actor.system(), Actor(user=boss, kind='staff', source='admin'),
                  Actor(user=agent, acting_as='admin')):
        with pytest.raises(Refused) as refused:
            run_command(actor, 'reveal_key', 'connection', conn.pk, {'key': 'password'})
        assert refused.value.status == 403, actor
    by_token = Client().post(f'/wcapi/connection/{conn.pk}/reveal_key/', '{"key": "password"}', content_type='application/json',
                             HTTP_X_SYNC_KEY=key)
    assert by_token.status_code == 401


def test_nothing_is_shown_when_the_log_cannot_be_written(monkeypatch):
    value = made_up()
    conn = connection(SMTP, password=value)
    client = owner()[1]
    client.raise_request_exception = False

    def no_log(*a, **k):
        raise RuntimeError('the log cannot be written')
    monkeypatch.setattr(Log, 'write', no_log)
    answer = _reveal(client, conn)
    assert answer.status_code == 500 and value not in answer.content.decode()


def test_a_key_that_is_not_set_or_not_named(shipped_access):
    conn, client = connection(SMTP, password=made_up()), owner()[1]
    assert _reveal(client, conn, 'api_key').status_code == 404
    assert _reveal(client, conn, 'pasted-by-mistake').status_code == 400
    assert 'pasted-by-mistake' not in _reveal(client, conn, 'pasted-by-mistake').content.decode()
    Connection.objects.filter(pk=conn.pk).update(owned_by='another / database')
    assert _reveal(client, conn).status_code == 409


def test_reveals_are_counted(settings):
    limit = int(settings.REST_FRAMEWORK['DEFAULT_THROTTLE_RATES']['reveal_key'].split('/')[0])
    conn, client = connection(SMTP, password=made_up()), owner()[1]
    answers = [_reveal(client, conn).status_code for _ in range(limit + 1)]
    assert answers == [200] * limit + [429]


def test_an_error_report_holds_no_shown_key():
    from common import error_reports
    assert error_reports.options()['include_local_variables'] is False
    assert error_reports.is_secret('encryption') and error_reports.is_secret('credentials')


@pytest.mark.parametrize('unlock', [['encryption'], ['ida', 'encryption']])
def test_the_unlock_signal_reaches_no_key(shipped_access, unlock):
    value = made_up()
    conn = connection(SMTP, password=value)
    answer = owner()[1].patch(f'/wcapi/connection/{conn.pk}/', {
        '_unlock': unlock, 'encryption': {'credentials': {'password': 'other'}}}, format='json')
    assert answer.status_code == 400 and value not in answer.content.decode()
    assert opened(conn)['password'] == value


# ── what a person is told of the keys ───────────────────────────────────

def test_a_connection_says_what_it_takes_and_what_is_set(shipped_access):
    client = command_roles.login('admin')[1]
    conn = connection(SMTP, password=made_up(), sync_key=made_up())
    rows = command_roles.result(command_roles.run(client, 'connection', conn.pk, 'keys'))['keys']
    assert [(r['name'], r['set'], r['enter']) for r in rows] == [
        ('username', False, True), ('password', True, True), ('sync_key', True, False)]
    refused = command_roles.run(client, 'connection', conn.pk, 'keep_keys', {'keys': {'sync_key': 'x'}})
    assert refused.status_code == 400


# ── an address that changes ─────────────────────────────────────────────

@pytest.mark.parametrize('change', [
    {'config': {'endpoint': 'smtp.elsewhere.test'}}, {'config': {'channel': 'agent_bus'}}, {'type': 'database'},
    {'config': {'carrier_code': 'dhl'}}], ids=['endpoint', 'channel', 'type', 'carrier'])
def test_a_changed_address_takes_the_keys_off_and_says_so(shipped_access, change):
    client = command_roles.login('admin')[1]
    conn = connection(SMTP, username='someone', password=made_up(), sync_key=made_up())
    answer = client.patch(f'/wcapi/connection/{conn.pk}/', change, format='json')
    assert answer.status_code == 200, answer.content
    assert not any(opened(conn).values())
    assert 'Enter them again' in ' '.join(answer.json()['data'].get('messages') or [])
    row = Log.objects.get(action='connection_keys_removed', record_id=conn.pk)
    assert row.config['details'] == {'keys': ['password', 'sync_key', 'username']}


def test_any_other_change_keeps_them(shipped_access):
    client = command_roles.login('admin')[1]
    value = made_up()
    conn = connection(SMTP, password=value)
    for change in ({'name': 'Ours'}, {'status': 'paused'}, {'config': {'help_url': 'https://h.example.test'}}):
        answer = client.patch(f'/wcapi/connection/{conn.pk}/', change, format='json')
        assert answer.status_code == 200 and not answer.json()['data'].get('messages'), answer.content
    assert opened(conn)['password'] == value


def test_turning_off_encryption_on_the_mail_login_takes_its_keys_off_and_turning_it_on_does_not():
    for before, after, kept in ((True, False, False), (None, False, False), (False, True, True), (None, True, True)):
        value = made_up()
        conn = connection({k: v for k, v in {**SMTP, 'use_tls': before}.items() if v is not None}, password=value)
        conn.config = {**conn.config, 'use_tls': after}
        conn.save()
        assert opened(conn)['password'] == (value if kept else ''), (before, after)


@pytest.mark.parametrize('leaf, other', [('port', 25), ('provider', 'x'), ('callback_endpoint', 'https://x.invalid')])
def test_so_does_a_change_of_these(leaf, other):
    conn = connection(SMTP, password=made_up())
    conn.config = {**SMTP, leaf: other}
    conn.save()
    assert not any(opened(conn).values())


def test_a_save_past_the_door_takes_them_off_too():
    """Django admin, a command, a task: the model does it, whichever columns the save names."""
    for fields in (None, ['config']):
        conn = connection(SMTP, password=made_up())
        conn.config = {**SMTP, 'endpoint': 'smtp.elsewhere.test'}
        conn.save(**({'update_fields': fields} if fields else {}))
        assert not any(opened(conn).values()), fields


# ── nothing leaves in a bundle ──────────────────────────────────────────

def test_no_package_carries_a_key_encrypted_or_not(settings, tmp_path, monkeypatch):
    from apps.core.management.commands import export_data
    from apps.core.services import demo_bundle
    value = made_up()
    call_command('seed_connections', only='conn-carrier-ups', verbosity=0, stdout=io.StringIO())
    from apps.sync.services.connections import set_credentials
    conn = Connection.objects.get(ida='conn-carrier-ups')
    set_credentials(conn, {'client_secret': value})
    conn.save()
    sealed = conn.encryption['credentials']['client_secret']['fernet']
    packed = json.dumps(demo_bundle.export_rows('sync.Connection', set()), default=str)
    assert conn.ida in packed
    monkeypatch.setattr(export_data.Command, '_pg_dump', lambda self, target_dir: None)
    settings.DATA_DIR = tmp_path
    call_command('export_data', stdout=io.StringIO())
    written = ''.join(f.read_text(errors='replace') for f in tmp_path.rglob('*') if f.is_file())
    for text in (packed, written):
        assert value not in text and sealed not in text and 'fernet' not in text


# ── the command ─────────────────────────────────────────────────────────

def _run(*args, **kw):
    out = io.StringIO()
    call_command('connection_keys', *args, stdout=out, **kw)
    return out.getvalue()


@pytest.fixture
def env(tmp_path, monkeypatch):
    path = tmp_path / '.env'
    path.write_text('DEBUG=False\n')
    monkeypatch.setattr('common.instance_env.env_path', lambda: path)
    return path


def test_make_writes_a_key_once_and_says_to_back_it_up(env, settings):
    settings.CONNECTION_KEYS_KEY = ''
    said = _run('make')
    [line] = [x for x in env.read_text().splitlines() if x.startswith('CONNECTION_KEYS_KEY=')]
    made = line.split('=', 1)[1]
    Fernet(made)
    assert made not in said and 'apart from the backups' in said and env.stat().st_mode & 0o077 == 0
    settings.CONNECTION_KEYS_KEY = made
    assert 'kept' in _run('make') and env.read_text().count(made) == 1


def test_make_replaces_a_damaged_key_only_while_nothing_needs_the_one_it_was(env, settings):
    conn = connection(password=made_up())
    env.write_text('CONNECTION_KEYS_KEY=damaged\n')
    settings.CONNECTION_KEYS_KEY = 'damaged'
    with pytest.raises(CommandError, match=str(conn.pk)):
        _run('make')
    assert env.read_text() == 'CONNECTION_KEYS_KEY=damaged\n'
    _run('clear', id=[conn.pk])
    assert 'not a key of the right form' in _run('make')
    [line] = [x for x in env.read_text().splitlines() if x.startswith('CONNECTION_KEYS_KEY=')]
    Fernet(line.split('=', 1)[1])


def test_make_refuses_when_keys_are_encrypted_and_their_key_is_gone(env, settings):
    conn = connection(password=made_up())
    settings.CONNECTION_KEYS_KEY = ''
    with pytest.raises(CommandError, match=str(conn.pk)):
        _run('make')
    assert 'CONNECTION_KEYS_KEY' not in env.read_text()
    _run('clear', id=[conn.pk])
    _run('make')


def test_the_key_is_changed_and_every_connection_follows(env, settings):
    first, value, sync = settings.CONNECTION_KEYS_KEY, made_up(), made_up()
    a, b = connection(password=value), connection(sync_key=sync)
    _run('make', replace=True)
    written = dict(x.split('=', 1) for x in env.read_text().splitlines() if '=' in x)
    assert written['CONNECTION_KEYS_PREVIOUS'] == first
    settings.CONNECTION_KEYS_KEY, settings.CONNECTION_KEYS_PREVIOUS = written['CONNECTION_KEYS_KEY'], first
    assert opened(a)['password'] == value            # opens with the earlier key meanwhile
    before = table_text()
    assert '2 Connection(s) would be' in _run('rotate', dry_run=True) and table_text() == before
    said = _run('rotate')
    assert '2 Connection(s) encrypted again' in said and value not in said
    settings.CONNECTION_KEYS_PREVIOUS = ''
    assert (opened(a)['password'], opened(b)['sync_key']) == (value, sync)
    assert '0 Connection(s) encrypted again' in _run('rotate') and 'Every key opens' in _run('check')


def test_rotate_changes_nothing_when_one_does_not_open(env, settings):
    lost = connection(password=made_up())
    settings.CONNECTION_KEYS_KEY = earlier = Fernet.generate_key().decode()
    connection(password=made_up())
    settings.CONNECTION_KEYS_KEY, settings.CONNECTION_KEYS_PREVIOUS = Fernet.generate_key().decode(), earlier
    before = table_text()
    with pytest.raises(CommandError, match=f'Connection {lost.pk} '):
        _run('rotate')
    with pytest.raises(CommandError, match=f'Connection {lost.pk} '):
        _run('check')
    assert table_text() == before


def test_only_the_service_touches_the_column():
    """One place: no other code reads or writes Connection.encryption."""
    from pathlib import Path
    from django.conf import settings
    allowed = {'apps/sync/services/connection_keys.py', 'apps/sync/models/connection.py',
               'apps/sync/management/commands/connection_keys.py', 'apps/sync/checks.py'}
    found = {str(p.relative_to(settings.BASE_DIR)) for folder in ('apps', 'common')
             for p in (Path(settings.BASE_DIR) / folder).rglob('*.py')
             if 'migrations' not in p.parts and '.encryption' in p.read_text()
             and any('.encryption' in line and not line.lstrip().startswith(('#', '"', "'"))
                     and ('.encryption =' in line or '.encryption[' in line or '.encryption.get' in line)
                     for line in p.read_text().splitlines())}
    assert found <= allowed, found - allowed
