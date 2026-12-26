"""A restored copy holds the original's Connections, keys included. It takes no bundle and answers
no token over them until a person says they are this database's (bundle door review B11; L7c-005)."""
import pytest
from django.test import RequestFactory
from rest_framework.test import APIClient

from apps.sync.models import Bundle, Connection
from apps.sync.services.athena_auth import set_athena_token, validate_athena

pytestmark = pytest.mark.django_db
KEY = 'k-' + 'c' * 30
TOKEN = 't-' + 'c' * 40


@pytest.fixture
def conn():
    c = Connection.objects.create(name='Partner', type='api', status='active')
    c.set_sync_key(KEY)
    set_athena_token(c, TOKEN)
    c.save()
    return c


def _as_a_copy(conn):
    Connection.objects.filter(pk=conn.pk).update(owned_by='another-installation/another_database')


def _receive():
    return APIClient().post('/wcapi/sync/receive/', {'payload': {'type': 'zz_test'}}, format='json', HTTP_X_SYNC_KEY=KEY)


def _athena():
    return validate_athena(RequestFactory().post('/', HTTP_AUTHORIZATION=f'Athena {TOKEN}'))


def test_this_databases_own_connection_answers(conn):
    assert Connection.by_sync_key(KEY).pk == conn.pk
    assert _receive().status_code == 200
    assert _athena()[0].pk == conn.pk


def test_a_copy_takes_no_bundle_by_the_originals_key(conn):
    _as_a_copy(conn)
    assert Connection.by_sync_key(KEY) is None
    assert _receive().status_code == 403 and not Bundle.objects.exists()
    assert APIClient().get('/wcapi/sync/bundle/zz-none/status/', HTTP_X_SYNC_KEY=KEY).status_code == 403


def test_a_copy_answers_no_athena_token(conn):
    _as_a_copy(conn)
    connection, refusal = _athena()
    assert connection is None and refusal.status_code == 403
