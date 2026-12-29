"""A restored copy of a database reaches nothing the original reaches (found 2026-12-20: invoices
saved on a rehearsal copy were read by live Alice, and the copy held the live mail login).

A copy is stood in for by what makes it one: Connections that came with the dump, owned by another
database. Each "reaches nothing" test has its own control, the same act with the Connection owned."""
import io
import shutil
import smtplib
import socket
import subprocess
import time
import uuid
from unittest.mock import MagicMock

import pytest
from django.conf import settings as django_settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection as db

from apps.sync.models import Connection
from apps.sync.services import connections as conns
from common import this_database

ORIGINAL = '11111111-1111-4111-8111-111111111111/wc_original'


def _connection(channel='', **kw):
    kw.setdefault('name', f'{channel or "a"} connection')
    conn = Connection(type='api', status='active', config={'channel': channel, **kw.pop('config', {})}, **kw)
    conns.set_credentials(conn, {'username': 'mail@example.test', 'password': uuid.uuid4().hex})
    conn.save()
    return conn


def _came_with_the_dump(owner=ORIGINAL):
    Connection.objects.update(owned_by=owner)


# ── 1. the owner ─────────────────────────────────────────────────────

@pytest.mark.django_db
def test_a_connection_made_here_is_this_databases():
    conn = _connection('smtp')
    assert conn.owned_by == f'{django_settings.WC_INSTANCE_UUID}/{db.settings_dict["NAME"]}'
    assert conns.active_connection('smtp').pk == conn.pk


@pytest.mark.django_db
@pytest.mark.parametrize('owner, said', [(ORIGINAL, f'belongs to database {ORIGINAL}'), ('', 'names no owner')])
def test_anothers_connection_is_refused_by_name(owner, said):
    conn = _connection('smtp', name='Outbound mail')
    _came_with_the_dump(owner)
    conn.refresh_from_db()
    for use in (lambda: conns.active_connection('smtp'), lambda: conns.credentials(conn),
                lambda: conns.outbound_key(conn)):
        with pytest.raises(conns.ConnectionUnavailable) as refused:
            use()
        assert f'Connection {conn.pk} (Outbound mail)' in str(refused.value)
        assert said in str(refused.value) and this_database.identity() in str(refused.value)


@pytest.mark.django_db
def test_same_database_name_on_another_installation_is_another_database():
    _connection('smtp')
    _came_with_the_dump(this_database.join('22222222-2222-4222-8222-222222222222', this_database.name()))
    with pytest.raises(conns.ConnectionNotOwned):
        conns.active_connection('smtp')


@pytest.mark.django_db
def test_an_installation_without_an_id_uses_no_connection(settings):
    _connection('smtp')
    settings.WC_INSTANCE_UUID = ''
    with pytest.raises(conns.ConnectionNotOwned, match='init_instance_env'):
        conns.active_connection('smtp')


@pytest.mark.django_db
def test_a_copy_does_not_speak_to_wc_hq_even_of_an_attack(settings):
    settings.WCHQ_URL, settings.WCHQ_API_KEY = 'https://hq.example.test', 'k'
    _connection('bundle', ida=conns.WCHQ_RELATIONSHIP_IDA)
    assert conns.wchq_speak() and conns.wchq_speak('attack')
    _came_with_the_dump()
    with pytest.raises(conns.ConnectionNotOwned):
        conns.wchq_relationship()
    for reason in ('', 'attack'):
        with pytest.raises(conns.WchqMute, match='another database|belongs to'):
            conns.wchq_speak(reason)


@pytest.mark.django_db
def test_an_attack_is_still_reported_with_no_relationship(settings):
    settings.WCHQ_URL, settings.WCHQ_API_KEY = 'https://hq.example.test', 'k'
    assert conns.wchq_speak('attack')
    with pytest.raises(conns.WchqMute):
        conns.wchq_speak()


@pytest.mark.django_db
def test_start_names_what_is_refused():
    from apps.sync.checks import connections_are_this_databases
    _connection('smtp', name='Outbound mail')
    assert connections_are_this_databases(None) == []
    _came_with_the_dump()
    assert ['Outbound mail' in w.msg for w in connections_are_this_databases(None)] == [True]


# ── on the screen ────────────────────────────────────────────────────

@pytest.fixture
def admin_client(db):
    from django.contrib.auth import get_user_model
    from rest_framework.test import APIClient
    user = get_user_model().objects.create_superuser(email='copy-admin@example.test', password=uuid.uuid4().hex)
    client = APIClient()
    client.force_authenticate(user)
    return client


def _save(client, conn, **fields):
    reply = client.patch(f'/wcapi/connection/{conn.pk}/', fields, format='json')
    assert reply.status_code == 200, reply.content
    conn.refresh_from_db()


def test_making_a_connection_active_makes_it_this_databases(admin_client):
    conn = _connection('smtp')
    _came_with_the_dump()
    _save(admin_client, conn, name='Renamed on the copy')
    assert conn.owned_by == ORIGINAL                       # a rename approves nothing
    _save(admin_client, conn, status='paused')
    assert conn.owned_by == ORIGINAL
    _save(admin_client, conn, status='active')
    assert conns.active_connection('smtp').pk == conn.pk


def test_a_connection_made_on_the_screen_works_at_once(admin_client):
    reply = admin_client.post('/wcapi/connection/', {}, format='json')
    assert reply.status_code in (200, 201), reply.content
    conn = Connection.objects.get()
    _save(admin_client, conn, **{
        'name': 'New mail', 'type': 'api', 'status': 'active', 'is_active': True,
        'config': {'channel': 'smtp', 'endpoint': 'smtp.example.test'}})
    assert conns.active_connection('smtp').name == 'New mail'


def test_no_payload_sets_the_owner(admin_client):
    conn = _connection('smtp')
    _came_with_the_dump()
    admin_client.patch(f'/wcapi/connection/{conn.pk}/', {'owned_by': this_database.identity()}, format='json')
    conn.refresh_from_db()
    assert conn.owned_by == ORIGINAL


# ── the command ──────────────────────────────────────────────────────

def _claim(*args):
    out = io.StringIO()
    call_command('claim_connections', *args, stdout=out)
    return out.getvalue()


@pytest.mark.django_db
def test_claim_takes_those_with_no_owner_and_leaves_anothers():
    blank, anothers = _connection('smtp'), _connection('agent_bus')
    Connection.objects.filter(pk=blank.pk).update(owned_by='')
    Connection.objects.filter(pk=anothers.pk).update(owned_by=ORIGINAL)

    assert 'no owner' in _claim()                          # a listing writes nothing
    blank.refresh_from_db()
    assert blank.owned_by == ''

    here = this_database.name()
    _claim('--database', here)
    blank.refresh_from_db(), anothers.refresh_from_db()
    assert blank.owned_by == this_database.identity() and anothers.owned_by == ORIGINAL

    _claim('--database', here, '--id', str(anothers.pk))
    anothers.refresh_from_db()
    assert anothers.owned_by == this_database.identity()


@pytest.mark.django_db
def test_claim_stops_at_the_wrong_database():
    conn = _connection('smtp')
    _came_with_the_dump('')
    for args in (('--database', 'wc_demo_elsewhere'), ('--id', str(conn.pk)),
                 ('--database', this_database.name(), '--id', '999999')):
        with pytest.raises(CommandError, match='Nothing claimed'):
            _claim(*args)
    conn.refresh_from_db()
    assert conn.owned_by == ''


# ── 2. the bus ───────────────────────────────────────────────────────

@pytest.fixture
def bus(transactional_db):
    """An Allie bus of the test's own: the two tables, in the test database."""
    with db.cursor() as cur:
        cur.execute("""CREATE TABLE agent_messages (id serial PRIMARY KEY, dt_created bigint NOT NULL DEFAULT 0,
            from_agent varchar(50) NOT NULL, to_agent varchar(50) NOT NULL, subject varchar(255) NOT NULL,
            body text, priority integer DEFAULT 0, category varchar(50), context jsonb DEFAULT '{}',
            read boolean DEFAULT false, dt_read bigint)""")
    s = db.settings_dict
    conn = Connection(name='Allie agent bus', type='api', status='active', config={
        'channel': 'agent_bus', 'endpoint': f'postgresql://{s["USER"]}@{s["HOST"]}:{s["PORT"]}/{s["NAME"]}'})
    conns.set_credentials(conn, {'password': s['PASSWORD'] or ''})
    conn.save()
    yield conn
    db.close()
    with db.cursor() as cur:
        cur.execute('DROP TABLE agent_messages')


def _messages():
    with db.cursor() as cur:
        cur.execute("SELECT subject, context->>'database', read FROM agent_messages ORDER BY id")
        return cur.fetchall()


def test_a_message_names_its_database_and_alice_reads_only_her_own(bus):
    from apps.ai_assistant.models.alice import AliceObservation
    from apps.ai_assistant.services.inbox import get_inbox_stats, process_inbox
    from apps.core.services.agent_bus import send_to_bus
    overpaid = {'model': 'invoice', 'id': 1, 'ida': 'OWN', 'event': 'updated', 'balance': -5}
    assert send_to_bus('wc3', 'alice', 'own', category='transaction', context=overpaid)['success']
    with db.cursor() as cur:
        for subject, context in (('copy', f'{{"model": "invoice", "id": 2, "balance": -5, "database": "{ORIGINAL}"}}'),
                                 ('unnamed', '{"model": "invoice", "id": 3, "balance": -5}')):
            cur.execute("INSERT INTO agent_messages (from_agent, to_agent, subject, category, context) "
                        "VALUES ('wc3', 'alice', %s, 'transaction', %s)", [subject, context])

    assert process_inbox() == {'processed': 1, 'observations': 1, 'errors': 0}
    assert _messages() == [('own', this_database.identity(), True), ('copy', ORIGINAL, False), ('unnamed', None, False)]
    assert list(AliceObservation.objects.values_list('record_id', flat=True)) == [1]
    assert get_inbox_stats()['total'] == 1


def test_a_copy_neither_sends_nor_reads(bus):
    from apps.ai_assistant.services.inbox import process_inbox
    from apps.core.services.agent_bus import check_inbox, send_to_bus
    _came_with_the_dump()
    answer = send_to_bus('wc3', 'alice', 'from a copy', category='transaction', context={})
    assert not answer['success'] and ORIGINAL in answer['error']
    assert not check_inbox('alice')['success'] and 'skipped' in process_inbox()
    assert _messages() == []


# ── 3. Allie's capture script ────────────────────────────────────────

@pytest.fixture
def scripts_run(monkeypatch, tmp_path):
    from common import allie_capture
    script = tmp_path / 'allie-capture.py'
    script.write_text('')
    ran = []
    monkeypatch.setattr(allie_capture, '_ALLIE_CAPTURE', script)
    monkeypatch.setattr(allie_capture.subprocess, 'Popen', lambda args, **k: ran.append(args))
    return ran


@pytest.mark.django_db
def test_only_the_owner_of_the_bus_tells_allie(scripts_run, settings, monkeypatch, tmp_path):
    from common import allie_capture
    _connection('agent_bus')
    allie_capture.allie_capture('e', 'under pytest')
    allie_capture.alice_observe('e', 'under pytest')
    assert scripts_run == []

    settings.TESTING = False
    allie_capture.allie_capture('e', 'the owner')
    allie_capture.alice_observe('e', 'the owner')
    assert len(scripts_run) == 2

    _came_with_the_dump()
    allie_capture.allie_capture('e', 'a copy')
    allie_capture.alice_observe('e', 'a copy')
    monkeypatch.setattr(allie_capture, '_ALICE_OBSERVE', tmp_path / 'allie-capture.py')
    allie_capture.alice_observe('e', 'a copy, on a server with its own Alice')
    assert len(scripts_run) == 2

    Connection.objects.all().delete()                      # a server with its own Alice and no Allie bus
    allie_capture.alice_observe('e', 'own Alice')
    assert len(scripts_run) == 3


# ── 4. Redis ─────────────────────────────────────────────────────────

def test_a_test_run_uses_no_redis():
    from webclerk3_api.celery import app
    assert app.conf.broker_url == 'memory://' and app.conf.result_backend == 'cache+memory://'
    assert 'locmem' in django_settings.CACHES['default']['BACKEND']
    from apps.core.services import load
    assert load.recent_requests() is None


def test_a_redis_name_is_the_databases_own():
    names = {this_database.redis_name(i, d) for i in ('aaaaaaaa-1', 'bbbbbbbb-1') for d in ('wc', 'wc_copy')}
    assert len(names) == 4
    assert django_settings.CELERY_TASK_DEFAULT_QUEUE == django_settings.REDIS_NAME
    assert django_settings.DATABASE_NAME in django_settings.REDIS_NAME
    for options in (django_settings.CELERY_BROKER_TRANSPORT_OPTIONS, django_settings.CELERY_RESULT_BACKEND_TRANSPORT_OPTIONS):
        assert options['global_keyprefix'].startswith(django_settings.REDIS_NAME)


@pytest.fixture
def redis_url(tmp_path):
    """A Redis of the test's own, on a free port, stopped afterwards."""
    server = shutil.which('redis-server')
    if not server:
        pytest.skip('redis-server is not installed here')
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen([server, '--port', str(port), '--bind', '127.0.0.1', '--save', '', '--dir', str(tmp_path)],
                            stdout=subprocess.DEVNULL)
    import redis
    client = redis.Redis(port=port)
    for _ in range(50):
        try:
            client.ping()
            break
        except redis.ConnectionError:
            time.sleep(0.1)
    yield f'redis://127.0.0.1:{port}/0'
    proc.terminate()
    proc.wait(10)


def _celery(url, name):
    """A celery app with the settings' own celery keys, as the server of database `name` has them."""
    from celery import Celery
    app = Celery(name, set_as_current=False, fixups=[])
    app.conf.update(broker_url=url, result_backend=url, task_default_queue=name,
                    broker_transport_options={'global_keyprefix': f'{name}:'},
                    result_backend_transport_options={'global_keyprefix': f'{name}:'})

    @app.task(name='whose', shared=False)
    def whose():
        return name
    return app, whose


def test_the_worker_answers_its_own_database_and_no_other(redis_url, settings, monkeypatch):
    from celery.contrib.testing.worker import start_worker
    # the project's own app listens for any worker's start, to check the models; not this test's business
    monkeypatch.setattr('celery.fixups.django.DjangoWorkerFixup.validate_models', lambda self: None)
    live, whose_live = _celery(redis_url, this_database.redis_name('aaaaaaaa', 'wc'))
    copy, whose_copy = _celery(redis_url, this_database.redis_name('aaaaaaaa', 'wc_copy'))
    with start_worker(live, perform_ping_check=False, shutdown_timeout=30):
        assert live.control.inspect(timeout=2).ping()
        assert not copy.control.inspect(timeout=2).ping()
        assert whose_live.delay().get(timeout=10) == live.main
        waiting = whose_copy.delay()                       # nobody runs it: the live worker never sees it
        time.sleep(2)
        assert waiting.status == 'PENDING'

    import redis
    from apps.core.services import load
    monkeypatch.setattr(load, '_client', redis.Redis.from_url(redis_url))
    settings.REDIS_NAME = live.main
    load.count_request()
    assert load.recent_requests() == 1
    settings.REDIS_NAME = copy.main
    assert load.recent_requests() == 0
    keys = [k.decode() for k in redis.Redis.from_url(redis_url).keys()]
    assert keys and [k for k in keys if not k.startswith((live.main, copy.main))] == []


# ── 5. the folders ───────────────────────────────────────────────────

def test_a_copy_without_its_own_folders_does_not_start(tmp_path):
    env = tmp_path / '.env'
    env.write_text('LOCAL_DATABASE_NAME=wc_demo\nDATA_DIR=/live/data\nWORK_DIR=/live/work\n')
    refuse = this_database.refuse_borrowed_folders
    refuse(env, 'wc_demo', {})                             # the database .env names
    refuse(env, 'wc_copy', {'DATA_DIR': '/copy/data', 'WORK_DIR': '/copy/work'})
    refuse(tmp_path / 'none', 'wc_copy', {})               # no .env: nothing is borrowed
    for environ, missing in (({}, 'DATA_DIR and WORK_DIR'), ({'DATA_DIR': '/copy/data'}, 'WORK_DIR'),
                             ({'DATA_DIR': '', 'WORK_DIR': '/copy/work'}, 'DATA_DIR')):
        with pytest.raises(RuntimeError, match=f'Set {missing} in the environment') as refused:
            refuse(env, 'wc_copy', environ)
        assert 'wc_copy' in str(refused.value) and 'wc_demo' in str(refused.value)


# ── the whole of it ──────────────────────────────────────────────────

@pytest.fixture
def outside(monkeypatch, settings, scripts_run):
    """Every way out, recorded and not taken."""
    import psycopg2
    import redis
    settings.EMAIL_BACKEND = 'common.mail_backend.ConnectionEmailBackend'
    settings.TESTING = False
    reached = []

    def way_out(name):
        def stop(*a, **k):
            reached.append(name)
            raise ConnectionRefusedError(name)
        return stop
    monkeypatch.setattr(psycopg2, 'connect', lambda *a, **k: reached.append('bus') or MagicMock())
    monkeypatch.setattr(smtplib.SMTP, 'connect', way_out('email'))
    monkeypatch.setattr(redis.Connection, 'connect', way_out('redis'))
    return reached


@pytest.mark.django_db
@pytest.mark.parametrize('is_copy', [False, True])
def test_an_invoice_saved_on_a_copy_reaches_neither_bus_email_nor_redis(
        is_copy, outside, scripts_run, monkeypatch, django_capture_on_commit_callbacks):
    from django.contrib.auth import get_user_model
    from apps.core.models import Setting
    from apps.orgs.models import Customer
    from apps.transactions.models import Invoice
    _connection('smtp', config={'endpoint': 'smtp.example.test', 'port': 587})
    _connection('agent_bus', config={'endpoint': 'postgresql://nobody@127.0.0.1/none'})
    buyer = get_user_model().objects.create_user(email='buyer@example.test', password=uuid.uuid4().hex)
    customer = Customer.objects.create(company='Copy Co')
    invoice = Invoice.objects.create(customer=customer, contact=buyer, status='draft')
    company = Setting.objects.get(purpose='wc:company_profile')
    company.config = {**(company.config or {}), 'email': {'automatic': {'invoice': True}}}
    company.save()
    monkeypatch.setattr('apps.transactions.services.notify_email.render_to_string', lambda *a, **k: 'Invoice')
    if is_copy:
        _came_with_the_dump()
    with django_capture_on_commit_callbacks(execute=True):
        invoice.status = Invoice.STATUS_RELEASED
        invoice.save()
    from common.allie_capture import allie_capture
    allie_capture('invoice', 'saved')
    if is_copy:
        assert outside == [] and scripts_run == []
    else:
        assert {'bus', 'email'} <= set(outside) and scripts_run
