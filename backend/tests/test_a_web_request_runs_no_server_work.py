"""POST /wcapi/ai/diagnose/ ran a database migration and restarted a service, and any login wrote the
device status (R-014)."""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact, Setting

pytestmark = pytest.mark.django_db
ANDI = 'andi@device-test.internal'
READINGS = {'cpu_temp_max_c': 65, 'memory_used_pct': 40}


def _client(role, email=None, **extra):
    client = APIClient()
    client.force_authenticate(user=Contact.objects.create(email=email or f'{role}-device@example.com', role=role, **extra))
    return client


def _status():
    return Setting.objects.filter(purpose='device_status').first()


@pytest.mark.parametrize('action', ['migrate', 'restart_celery', 'reindex'])
def test_the_diagnosis_takes_no_action(action, monkeypatch):
    from apps.ai_assistant import views
    monkeypatch.setattr(views, 'call_command', lambda *a, **k: pytest.fail('a command ran'))
    assert _client('admin').post('/wcapi/ai/diagnose/', {'action': action}, format='json').status_code == 405


@pytest.mark.parametrize('path', ['/wcapi/ai/diagnose/', '/wcapi/ai/reindex/'])
def test_the_staff_tick_box_opens_no_admin_route(path):
    client = _client('sales', is_staff=True)
    answer = client.get(path) if 'diagnose' in path else client.post(path, {}, format='json')
    assert answer.status_code == 403


@pytest.mark.parametrize('role', ['customer', 'sales', 'admin', 'agent'])
def test_only_this_instances_andi_reports_the_device(role):
    assert _client(role).post('/wcapi/ai/device-status/', READINGS, format='json').status_code == 403
    assert _status() is None


def test_with_no_andi_marked_nobody_does(settings):
    settings.ANDI_WC_EMAIL = ANDI                    # the address alone is no identity
    assert _client('agent', email=ANDI).post('/wcapi/ai/device-status/', READINGS, format='json').status_code == 403


def test_andi_reports_twice_and_one_setting_holds_the_last():
    andi = _client('agent', email=ANDI, config={'agent': {'key': 'andi'}})
    first = andi.post('/wcapi/ai/device-status/', READINGS, format='json')
    assert first.status_code == 200, first.content
    second = andi.post('/wcapi/ai/device-status/', {'cpu_temp_max_c': 90}, format='json')
    assert (first.json()['data']['created'], second.json()['data']['created']) == (True, False)
    assert Setting.objects.filter(purpose='device_status').count() == 1 and _status().config['cpu_temp_max_c'] == 90
    assert 'memory_used_pct' not in _status().config            # no longer read, so no longer said
    assert andi.get('/wcapi/ai/device-status/').json()['data']['cpu_temp_max_c'] == 90


def test_a_customer_does_not_read_it():
    assert _client('customer').get('/wcapi/ai/device-status/').status_code == 403
