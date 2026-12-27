"""WC_HQ's token is kept on its Connection, where no login can read it, and never in a Setting
(D3-04, 2026-12-25: the /setup page saved it in one)."""
import importlib
import secrets

import pytest
from django.core.exceptions import ValidationError

from apps.core.models import Setting
from apps.sync.models import Connection
from apps.sync.services.athena_auth import athena_token
from tests.utils import sign_in

pytestmark = pytest.mark.django_db


@pytest.fixture
def upstream(db):
    return Connection.objects.create(ida='wchq-conn-upstream', name='WC_HQ Upstream', type='api', status='active',
                                     config={'channel': 'bundle'})


def _login(client, django_user_model, role, **kw):
    user = django_user_model.objects.create_user(email=f'{role}@wc.test', password='x', username='', role=role, **kw)
    return sign_in(client, user)


def _keep(client, conn, token):
    return client.post(f'/wcapi/connection/{conn.pk}/athena_token/', {'token': token}, content_type='application/json')


@pytest.mark.parametrize('extra', [{'is_superuser': True}, {}], ids=['superuser', 'plain admin'])
def test_the_token_is_kept_and_no_read_shows_it(client, django_user_model, upstream, extra):
    token, sync = secrets.token_hex(32), secrets.token_hex(32)
    upstream.set_sync_key(sync)
    upstream.save()
    boss = _login(client, django_user_model, 'admin', **extra)
    answer = _keep(boss, upstream, token)
    assert answer.status_code == 200, answer.content
    upstream.refresh_from_db()
    assert athena_token(upstream) == token
    # The whole answer, its record included (L9-002: the command answer is projected as a read is).
    body = answer.content.decode()
    assert token not in body and sync not in body and 'encryption' not in answer.json()['data']['record']
    read = boss.get(f'/wcapi/connection/{upstream.pk}/').content.decode()
    assert token not in read and sync not in read
    assert token not in str(upstream.comments) + str(upstream.metadata)


@pytest.mark.parametrize('role', ['customer', 'vendor', 'sales'])
def test_only_who_may_edit_connections_keeps_one(client, django_user_model, upstream, role):
    answer = _keep(_login(client, django_user_model, role), upstream, secrets.token_hex(32))
    assert answer.status_code in (403, 404)
    upstream.refresh_from_db()
    assert athena_token(upstream) == ''


def test_another_connection_or_no_token_is_refused(client, django_user_model, upstream):
    boss = _login(client, django_user_model, 'admin', is_superuser=True)
    other = Connection.objects.create(name='Partner', type='api', status='active')
    assert _keep(boss, other, secrets.token_hex(32)).status_code == 409
    assert _keep(boss, upstream, '').status_code == 400


def test_the_secret_guard_opens_for_that_door_only(client, django_user_model, upstream):
    boss = _login(client, django_user_model, 'admin', is_superuser=True)
    saved = boss.put(f'/wcapi/connection/{upstream.pk}/', {'comment': f'athena token: {secrets.token_hex(32)}'},
                     content_type='application/json')
    assert saved.status_code == 422


def test_the_setting_refuses_the_token():
    with pytest.raises(ValidationError, match='credential'):
        Setting.authorized_create(purpose='wc:wchq_connection', name='WCHQ', config={'athena_token': 'any'})
    assert Setting.authorized_create(purpose='wc:wchq_connection', name='WCHQ',
                                     config={'subscription': {'subscribed': True}}).pk


@pytest.mark.parametrize('has_connection', [True, False])
def test_the_migration_empties_the_setting(request, has_connection):
    from django.apps import apps
    conn = request.getfixturevalue('upstream') if has_connection else None
    token = secrets.token_hex(32)
    setting = Setting.authorized_create(purpose='wc:wchq_connection', name='WCHQ', config={'subscribed': True})
    Setting.objects.filter(pk=setting.pk).update(config={'subscribed': True, 'athena_token': token})
    importlib.import_module('apps.sync.migrations.0014_wchq_token_out_of_the_setting').move_token(apps, None)
    importlib.import_module('apps.sync.migrations.0017_encrypt_connection_keys').encrypt(apps, None)
    setting.refresh_from_db()
    assert setting.config == {'subscribed': True}
    if conn:
        conn.refresh_from_db()
        assert athena_token(conn) == token
