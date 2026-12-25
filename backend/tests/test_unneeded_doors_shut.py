"""HTTP doors that nothing needed are gone (fix seat w1, 2026-12-25; second scrub D1, D2).

A route no screen and no agent calls is a door with no user. Each address below once had a
view of its own; it must no longer reach that view. Addresses that begin ``wcapi/_`` now fall
to the system dispatcher, which knows no such action and says so; the rest fall to the REST
channel or to nothing.
"""
import pytest
from django.urls import Resolver404, resolve
from rest_framework.test import APIClient

from apps.core.models import Contact

pytestmark = pytest.mark.django_db

#: (address, the view class that used to answer it)
REMOVED = [
    ('/wcapi/_sample_data/', 'SampleDataView'),           # D1-01 / D2-01
    ('/wcapi/_component_parade_preview/', 'ComponentParadePreviewView'),   # L8b-041 / D2-02
]


def _view_name(path):
    try:
        match = resolve(path)
    except Resolver404:
        return None
    return getattr(match.func, 'view_class', match.func).__name__


def _client(role):
    user = Contact.objects.create(email=f'{role}-doors@example.com', role=role)
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.mark.parametrize('path,old_view', REMOVED)
def test_a_removed_address_no_longer_reaches_its_old_view(path, old_view):
    assert _view_name(path) != old_view


def test_sample_data_answers_no_one_with_a_file():
    """D1-01: the route joined the caller's ``model`` text into a file path. It is gone, so a
    name that is a real sample file gets the dispatcher's 'unknown action', even for an admin."""
    response = _client('admin').get('/wcapi/_sample_data/', {'model': 'invoice'})
    assert response.status_code == 404
    assert 'lines' not in response.json().get('data', {})


def test_component_preview_hands_no_one_a_model_s_rows():
    """L8b-041: the route answered any login with the newest rows of any model, every column.
    It is gone; the screens read sample rows through the channel, under the role's lists."""
    Contact.objects.create(email='seen-by-preview@example.com', role='customer')
    response = _client('admin').get('/wcapi/_component_parade_preview/', {'model': 'contact'})
    assert response.status_code == 404
    assert 'seen-by-preview@example.com' not in response.content.decode()


STAFF_PARADES = ['/wcapi/_component_parade/?type=list', '/wcapi/_setting_parade_manifest/',
                 '/wcapi/_setting_parade_preview/?setting_id=1']


@pytest.mark.parametrize('path', STAFF_PARADES)
@pytest.mark.parametrize('role', ['customer', 'vendor', 'user'])
def test_the_layout_and_setting_parades_are_for_staff(path, role):
    """D1-04: these answered any login, a self-registered customer included."""
    assert _client(role).get(path).status_code == 403


def test_a_staff_role_walks_the_setting_parade():
    """Read through the channel's rows (visible_queryset): the test Settings are unpublished
    (security_level 0), which an admin sees and a sales login, like on the channel, does not."""
    client = _client('admin')
    manifest = client.get('/wcapi/_setting_parade_manifest/')
    assert manifest.status_code == 200
    body = manifest.json()
    first = body.get('data', body)['groups'][0]['settings'][0]
    preview = client.get('/wcapi/_setting_parade_preview/', {'setting_id': first['id']})
    assert preview.status_code == 200
    assert client.get('/wcapi/_component_parade/', {'type': 'list'}).status_code == 200

    sales = _client('sales')
    body = sales.get('/wcapi/_setting_parade_manifest/').json()
    assert body.get('data', body)['total_settings'] == 0
    assert sales.get('/wcapi/_setting_parade_preview/', {'setting_id': first['id']}).status_code == 404


# ── The wcapi/_<action>/ catch-all (D1-06) ───────────────────────────────────

def test_the_dispatcher_refuses_a_stranger_for_an_action_not_named_public(monkeypatch):
    """It was AllowAny by class: the next action added would have been open to strangers."""
    from apps.core.views.system_dispatch import SystemDispatchView
    from rest_framework.response import Response
    monkeypatch.setitem(SystemDispatchView.ACTIONS, 'w1_probe', '_handle_w1_probe')
    monkeypatch.setattr(SystemDispatchView, '_handle_w1_probe',
                        lambda self, request: Response({'reached': True}), raising=False)
    assert APIClient().get('/wcapi/_w1_probe/').status_code in (401, 403)
    assert _client('customer').get('/wcapi/_w1_probe/').status_code == 200


def test_the_dispatcher_does_not_list_its_actions_to_a_stranger():
    response = APIClient().get('/wcapi/_no_such_action/')
    assert response.status_code in (401, 403)
    assert 'pjpv' not in response.content.decode()


def test_the_public_actions_are_the_two_named():
    from apps.core.views.system_dispatch import SystemDispatchView
    assert SystemDispatchView.PUBLIC_ACTIONS == {'pjpv_fields', 'pjpv_envelopes'}
    assert SystemDispatchView.PUBLIC_ACTIONS <= set(SystemDispatchView.ACTIONS)
    assert APIClient().get('/wcapi/_pjpv_fields/', {'envelope': 'totals'}).status_code == 200
