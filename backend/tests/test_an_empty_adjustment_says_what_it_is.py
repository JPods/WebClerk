"""An inventory adjustment started and not yet given a line still says it is one (scrub S1, 2026-12-29).

The screen starts an adjustment by saving ``kind: 'count'`` with an empty ``config.adjustment``, and picks the
adjustment form from that mark when the record has no restate line yet. The door must keep the mark and serve it."""
import pytest

from tests.command_roles import login, shipped_access  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]


def _started(client):
    made = client.post('/wcapi/workorder/', {}, format='json')
    assert made.status_code in (200, 201), made.content
    pk = made.json()['data']['id']
    saved = client.put(f'/wcapi/workorder/{pk}/', {'kind': 'count', 'config': {'adjustment': {}}}, format='json')
    assert saved.status_code == 200, saved.content
    read = client.get(f'/wcapi/workorder/{pk}/')
    assert read.status_code == 200, read.content
    return read.json()['data']['record']


@pytest.mark.parametrize('role', ['admin', 'accounting', 'warehouse', 'production'])
def test_the_mark_is_kept_and_served_to_each_role_that_adjusts(shipped_access, role):
    record = _started(login(role)[1])
    assert record['kind'] == 'count'
    assert isinstance(record['config'].get('adjustment'), dict), record['config']
    assert not record.get('lines')


def test_a_plain_count_carries_no_mark(shipped_access):
    client = login('admin')[1]
    pk = client.post('/wcapi/workorder/', {}, format='json').json()['data']['id']
    assert client.put(f'/wcapi/workorder/{pk}/', {'kind': 'count'}, format='json').status_code == 200
    record = client.get(f'/wcapi/workorder/{pk}/').json()['data']['record']
    assert not (record.get('config') or {}).get('adjustment')
