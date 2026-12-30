"""The one read channel (Bill, 2026-09-23).

"All /GET/ should flow through one channel with authorization required to do more than
see items with publish = 1." Publish is security_level (0 = unpublished, readmes/96); the
anonymous visitor is the public role in code, access.PUBLIC_READ: items only, public leaves
only.
"""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.services import access
from apps.core.services.door import Actor
from apps.core.services.record_serialize import visible_queryset
from apps.products.models import Item
from apps.transactions.models import Quote
from tests.utils import wcapi_get

pytestmark = pytest.mark.django_db


@pytest.fixture
def items(db):
    published = Item.objects.create(
        ida='PUB-1', name='Published widget', sku='PUB-1', security_level=access.PUBLIC_LEVEL,
        price={'retail': 20.0, 'wholesale': 12.0, 'distributor': 10.0, 'msrp': 25.0,
               'currency': 'USD'},
        cost={'unit': 7.0},
    )
    unpublished = Item.objects.create(ida='HID-1', name='Hidden widget', sku='HID-1')
    # The public catalogue ships off (Q645); these tests are of what a visitor reads when it is on.
    from apps.core.models import Setting
    company = Setting.objects.get(purpose='wc:company_profile')
    company.config = {**(company.config or {}), 'webserving': {'public_search': True}}
    company.save()
    return published, unpublished


def test_anonymous_sees_only_published_items(items):
    published, unpublished = items
    _cls, qs = visible_queryset('item', actor=Actor.anonymous())
    assert list(qs.values_list('pk', flat=True)) == [published.pk]


def test_anonymous_sees_no_other_model(items):
    Contact.objects.create(email='someone@example.com', security_level=access.PUBLIC_LEVEL)
    _cls, qs = visible_queryset('contact', actor=Actor.anonymous())
    assert not qs.exists()


def test_anonymous_get_projects_to_public_leaves(items):
    published, _ = items
    response = wcapi_get(APIClient(), {'model_name': 'item'})
    assert response.status_code == 200
    rows = response.json()['data']['results']
    assert [r['ida'] for r in rows] == ['PUB-1']
    row = rows[0]
    assert row['price'] == {'retail': 20.0, 'currency': 'USD'}
    for private in ('cost', 'vendor_id', 'margin_pct', 'quantity', 'metadata', 'gls'):
        assert private not in row


def test_anonymous_get_unpublished_item_by_id_is_empty(items):
    _, unpublished = items
    response = wcapi_get(APIClient(), {'model_name': 'item', 'id': unpublished.pk})
    assert response.status_code == 200
    assert response.json()['data']['record'] is None


def test_anonymous_get_of_a_non_public_model_is_refused(items):
    response = wcapi_get(APIClient(), {'model_name': 'contact'})
    assert response.status_code == 401


def test_anonymous_search_matches_public_text_leaves_only(items):
    response = wcapi_get(APIClient(), {'model_name': 'item', 'search': 'widget'})
    assert [r['ida'] for r in response.json()['data']['results']] == ['PUB-1']


def test_action_cannot_reach_a_record_its_caller_cannot_read(db):
    """A portal customer runs no command but pay (Bill, 2026-09-28), so a convert is refused
    before any record is looked up: 403 command_not_permitted, the same for every quote."""
    quote = Quote.objects.create(status='planned')
    portal = Contact.objects.create(email='portal@example.com', role='customer')
    client = APIClient()
    client.force_authenticate(user=portal)
    response = client.post(f'/wcapi/quote/{quote.pk}/to_order/', {}, format='json')
    assert response.status_code == 403
    assert 'command_not_permitted' in str(response.content)


# ── Gate 1: security_level ──────────────────────────────────────────────

def _person(role, **extra):
    return Contact.objects.create(email=f'{role}-lvl@example.com', role=role, **extra)


@pytest.mark.parametrize('role, seen', [
    ('customer', {1, 2}),
    ('vendor', {1, 2, 3}),
    ('rep', {1, 2, 3}),
    ('support', {1, 2, 3, 4}),
    ('agent', {1, 2, 3, 4}),
    ('admin', {0, 1, 2, 3, 4, 5, 9}),
])
def test_level_ladder(role, seen):
    """Staff see 0 (unpublished); everyone else sees 0 < level <= their ceiling."""
    for level in (0, 1, 2, 3, 4, 5, 9):
        Item.objects.create(ida=f'LVL-{level}', name=f'L{level}', security_level=level)
    q = access.level_q(Actor(user=_person(role)))
    assert set(Item.objects.filter(q).values_list('security_level', flat=True)) == seen


@pytest.mark.parametrize('role, reads_it', [
    ('production', True), ('admin', True),
    ('accounting', False), ('sales', False), ('warehouse', False), ('support', False), ('agent', False),
    ('rep', False), ('vendor', False), ('customer', False),
])
def test_an_unpublished_item_is_read_by_production_and_admin(role, reads_it):
    """One rule, where read access is decided (access.level_q for the model): Q889. No other model's rows at 0 are
    opened by it."""
    from apps.orgs.models import OrgBase
    Item.objects.create(ida='UNPUB', name='x', security_level=0)
    OrgBase.objects.create(company='Hidden Co', org_type='customer', security_level=0)
    actor = Actor(user=_person(role))
    assert Item.objects.filter(access.level_q(actor, 'item')).exists() is reads_it
    assert OrgBase.objects.filter(access.level_q(actor, 'customer')).exists() is (role == 'admin')
    assert Item.objects.filter(access.level_q(actor)).exists() is (role == 'admin')


def test_a_login_with_no_role_sees_nothing():
    Item.objects.create(ida='LVL-NR', name='x', security_level=1)
    assert not Item.objects.filter(access.level_q(Actor(user=_person('user')))).exists()


def test_new_records_start_where_bill_ruled():
    """Items start unpublished, at 0 (Bill, 2026-12-30, Q889: an item is "set to 0 when it is unpublished. Should be
    viewable by production and admin"); every other new record starts at 1 so its creator sees it (Bill, 2026-09-23)."""
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    admin = _person('admin', is_staff=True, is_superuser=True)
    item = save_record(Actor(user=admin), {'model_name': 'item', 'ida': 'NEW-I', 'name': 'n'})
    quote = save_record(Actor(user=admin), {'model_name': 'quote'})
    assert Item.objects.get(pk=item.obj_id).security_level == 0
    assert Quote.objects.get(pk=quote.obj_id).security_level == 1


# ── A person's own record ───────────────────────────────────────────────

def test_a_login_with_no_role_reaches_its_own_contact_and_no_other():
    """Bill, 2026-09-23: a person always reaches their own contact, role or none."""
    me = Contact.objects.create(email='me@example.com', role='user')
    other = Contact.objects.create(email='other@example.com', role='user', security_level=1)
    _cls, qs = visible_queryset('contact', actor=Actor(user=me))
    assert set(qs.values_list('pk', flat=True)) == {me.pk}
    assert other.pk not in set(qs.values_list('pk', flat=True))


def test_a_login_with_no_role_may_not_create():
    """The create gate: a role with no block for the model creates nothing."""
    from apps.core.services.door import Actor, Refused
    from apps.core.services.save import save_record
    me = Contact.objects.create(email='nocreate@example.com', role='user')
    with pytest.raises(Refused) as refused:
        save_record(Actor(user=me), {'model_name': 'quote'})
    assert refused.value.status == 403
    assert refused.value.code == 'create_not_permitted'
