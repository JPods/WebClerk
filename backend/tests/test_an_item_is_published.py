"""Workflow, Publish on an item (item~publish), and who sees an item before and after.

Bill, 2026-12-30: "Items that are not published can be seen in the item.list by admin and production. They cannot
be seen by others until published. ... the purpose of unpublished items is so they can be properly organized before
being released to general view." The command is the lead's decision on a guess; the owner has not ruled on it.
"""
import pytest

from tests.command_roles import login, run, shipped_access  # noqa: F401

pytestmark = pytest.mark.django_db

PUBLISHERS = ('production', 'admin', 'superuser')
#: Every other role that signs in. None of them sees an unpublished item, in the list or by its address.
OTHERS = ('accounting', 'sales', 'warehouse', 'support', 'agent', 'rep', 'customer', 'vendor')


def _login(role):
    """A person of this role, with the organization a role from outside signs in for."""
    from apps.orgs.models import OrgBase
    if role == 'superuser':
        return login('admin', is_superuser=True)
    if role in ('rep', 'customer', 'vendor'):
        org = OrgBase.objects.create(company=f'ZZ {role}', org_type=role, is_active=True, security_level=1)
        return login(role, **{role: org})
    return login(role)


def _unpublished(name='zz waiting'):
    """An item as + Add leaves it, named so it can be found."""
    from apps.products.models import Item
    client = login('production')[1]
    made = client.post('/wcapi/item/', {}, format='json').json()['data']
    saved = client.put(f"/wcapi/item/{made['id']}/", {'id': made['id'], 'name': name}, format='json')
    assert saved.status_code == 200, saved.content
    item = Item.objects.get(pk=made['id'])
    assert item.security_level == 0
    return item


def _listed(client, item) -> bool:
    answer = client.get('/wcapi/item/', {'ida': item.ida})
    return answer.status_code == 200 and [r['id'] for r in answer.json()['data']['results']] == [item.pk]


def _opened(client, item) -> bool:
    answer = client.get(f'/wcapi/item/{item.pk}/')
    return answer.status_code == 200 and (answer.json()['data'].get('record') or {}).get('id') == item.pk


@pytest.mark.parametrize('role', PUBLISHERS)
def test_an_unpublished_item_is_in_the_list_of_admin_and_production(shipped_access, role):  # noqa: F811
    item = _unpublished()
    client = _login(role)[1]
    assert _listed(client, item) and _opened(client, item)


@pytest.mark.parametrize('role', OTHERS)
def test_nobody_else_sees_it_until_it_is_published(shipped_access, role):  # noqa: F811
    item = _unpublished()
    client = _login(role)[1]
    assert not _listed(client, item) and not _opened(client, item)
    published = run(login('production')[1], 'item', item.pk, 'publish')
    assert published.status_code == 200, published.content
    # A vendor's shipped scope is the items linked to that vendor and flagged for it: publishing opens none to them.
    assert role == 'vendor' or (_listed(client, item) and _opened(client, item))


@pytest.mark.parametrize('role', PUBLISHERS)
def test_production_an_admin_and_a_superuser_publish(shipped_access, role):  # noqa: F811
    from common.levels import PUBLISHED_LEVEL
    item = _unpublished()
    answer = run(_login(role)[1], 'item', item.pk, 'publish')
    assert answer.status_code == 200, answer.content
    result = answer.json()['data']['result']
    assert result['published'] is True and result['already_published'] is False
    assert f'Item {item.ida} is published' in result['messages'][0]
    item.refresh_from_db()
    assert item.security_level == PUBLISHED_LEVEL == 1
    assert item.name == 'zz waiting'
    assert any('item~publish' in (said.get('mgs') or '') for said in (item.comments or {}).get('process') or [])


def test_what_publish_sets_is_what_the_shipped_published_items_carry():
    """The demonstration data's items are all at 1, and that is what Publish gives."""
    import json
    from pathlib import Path
    from common.levels import PUBLISHED_LEVEL
    items = json.loads((Path(__file__).resolve().parents[1] / 'demo-bundle.json').read_text())['data']['products.Item']
    assert items and {row['security_level'] for row in items} == {PUBLISHED_LEVEL}


@pytest.mark.parametrize('role', [r for r in OTHERS if r not in ('customer', 'vendor')])
def test_a_role_that_may_not_publish_is_told_who_does(shipped_access, role):  # noqa: F811
    item = _unpublished()
    refused = run(_login(role)[1], 'item', item.pk, 'publish')
    assert refused.status_code == 403, refused.content
    assert refused.json()['error']['code'] == 'command_not_permitted'
    assert 'is done by these roles: admin, production. Ask someone who has one of them.' in refused.json()['message']
    item.refresh_from_db()
    assert item.security_level == 0


@pytest.mark.parametrize('role', ['customer', 'vendor'])
def test_someone_outside_the_company_does_not_publish(shipped_access, role):  # noqa: F811
    item = _unpublished()
    refused = run(_login(role)[1], 'item', item.pk, 'publish')
    assert refused.status_code == 403 and 'is done by company staff' in refused.json()['message'], refused.content
    item.refresh_from_db()
    assert item.security_level == 0


def test_an_item_published_already_is_said_so_and_nothing_is_written(shipped_access):  # noqa: F811
    item = _unpublished()
    client = login('admin')[1]
    assert run(client, 'item', item.pk, 'publish').status_code == 200
    item.refresh_from_db()
    version, comments = item.version, item.comments
    again = run(client, 'item', item.pk, 'publish')
    assert again.status_code == 200, again.content
    result = again.json()['data']['result']
    assert result['published'] is False and result['already_published'] is True
    assert result['messages'] == [f'Item {item.ida} is already published; nothing was changed.']
    item.refresh_from_db()
    assert (item.security_level, item.version) == (1, version)
    # An item an employee-only save raised is published too, and is left where it is.
    type(item).objects.filter(pk=item.pk).update(security_level=4)
    assert run(client, 'item', item.pk, 'publish').json()['data']['result']['already_published'] is True
    item.refresh_from_db()
    assert item.security_level == 4 and len((item.comments or {}).get('process') or []) >= len((comments or {}).get('process') or [])


def test_the_words_to_someone_who_waits_name_the_command(shipped_access):  # noqa: F811
    made = login('accounting')[1].post('/wcapi/item/', {}, format='json').json()['data']
    assert 'Production or an admin fills it in and publishes it: they open the item and choose Workflow, Publish.' in made['not_published']
    assert 'security_level' not in made['not_published']
