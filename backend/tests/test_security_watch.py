"""The nightly check of Connections and the alert on unsigned saves (Bill, 2026-12-18, Q358)."""
import pytest
from django.core.cache import cache
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from apps.core.models import Action, Contact
from apps.sync.models import Connection

pytestmark = pytest.mark.django_db


def _conn(name, **config):
    return Connection.objects.create(name=name, type='api', status='active', config=config)


def _run():
    from apps.sync.services import connection_sunset
    return connection_sunset.run()


def test_an_expired_connection_is_switched_off_and_the_owner_is_told_once():
    admin = Contact.objects.create(email='owner@example.com', role='admin')
    gone, ms = _conn('Old partner', sunset='2026-01-31'), _conn('Old too', sunset_date=1)
    kept = [_conn('No end'), _conn('Later', sunset='2999-01-01T00:00:00Z'), _conn('Odd', sunset='soon')]
    out = _run()
    assert out['switched_off'] == [gone.pk, ms.pk] and out['no_sunset'] == 1 and out['unreadable'] == 1
    gone.refresh_from_db()
    assert not gone.is_active and Connection.by_sync_key('') is None
    assert all(Connection.objects.get(pk=c.pk).is_active for c in kept)
    told = Action.objects.get(purpose='connection-expired')
    assert told.assigned_to[0]['id'] == admin.pk and 'Old partner' in told.description['en']
    assert _run()['switched_off'] == [] and Action.objects.filter(purpose='connection-expired').count() == 1


def test_with_nobody_to_tell_nothing_is_switched_off():
    c = _conn('Old partner', sunset='2026-01-31')
    assert _run()['switched_off'] == []
    c.refresh_from_db()
    assert c.is_active


def test_if_the_telling_fails_the_connection_stays_on(monkeypatch):
    Contact.objects.create(email='owner@example.com', role='admin')
    c = _conn('Old partner', sunset='2026-01-31')

    def fail(*a, **k):
        raise RuntimeError('no action')
    monkeypatch.setattr(Action, 'save', fail)
    with pytest.raises(RuntimeError):
        _run()
    c.refresh_from_db()
    assert c.is_active


def test_a_date_counts_through_its_day():
    from datetime import datetime, timezone
    from apps.sync.services.connection_sunset import audit
    _conn('Today', sunset='2026-12-18')
    assert not audit(datetime(2026, 12, 18, 23, 0, tzinfo=timezone.utc))['expired']
    assert audit(datetime(2026, 12, 19, 0, 0, tzinfo=timezone.utc))['expired']


def test_the_check_is_on_the_nightly_schedule(settings):
    from apps.ai_assistant import tasks
    names = [e['task'] for e in settings.CELERY_BEAT_SCHEDULE.values()]
    assert 'apps.ai_assistant.tasks.connection_sunset_task' in names and tasks.connection_sunset_task


@pytest.fixture
def told(monkeypatch):
    from common.middleware import security_checks
    security_checks._unsigned_saves.clear()
    calls = []
    monkeypatch.setattr(security_checks.SecurityAlertMiddleware, '_alice_observe',
                        staticmethod(lambda event, message: calls.append((event, message))))
    yield calls
    security_checks._unsigned_saves.clear()


def _signed_in(role):
    user = Contact.objects.create(email=f'{role}@example.com', role=role)
    token = RefreshToken.for_user(user).access_token
    token['role'] = role
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')
    return user, client


def _save(client, n):
    record = Action.objects.create(action={'en': 'call'}, security_level=1)
    for i in range(n):
        record.refresh_from_db()
        response = client.put(f'/wcapi/action/{record.pk}/', {'priority': i % 3 + 1, 'version': record.version},
                              format='json')
        assert response.status_code == 200, response.content


def test_ten_unsigned_saves_tell_alice(told):
    user, client = _signed_in('admin')
    _save(client, 9)
    client.put('/wcapi/item/999999/', {'name': 'x'}, format='json')          # refused: not a save
    assert [c for c in told if c[0] == 'unsigned_saves'] == []
    _save(client, 1)
    [(_, message)] = [c for c in told if c[0] == 'unsigned_saves']
    assert f'User {user.pk} ' in message and '10' in message


def test_agents_never_sign_and_are_not_reported(told):
    _save(_signed_in('agent')[1], 10)
    assert [c for c in told if c[0] == 'unsigned_saves'] == []


def test_the_signing_key_outlives_a_refresh():
    cache.clear()
    user = Contact.objects.create(email='tab@example.com', role='admin')
    old = RefreshToken.for_user(user)
    old['athena_key'] = 'a' * 32
    client = APIClient()
    for _ in range(2):                                    # and the refresh after that one
        client.cookies['refresh_token'] = str(old)
        response = client.post('/wcapi/token_refresh/', {}, format='json')
        assert AccessToken(response.json()['data']['access'])['athena_key'] == 'a' * 32
        old = client.cookies['refresh_token'].value
