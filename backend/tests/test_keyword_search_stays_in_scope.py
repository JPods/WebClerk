"""A keyword finds only rows the caller may see: inside their scope and their level (S2-024)."""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact, Setting
from apps.core.services import access
from apps.orgs.models import OrgBase
from apps.transactions.models import Order
from tests.utils import wcapi_get

pytestmark = pytest.mark.django_db


@pytest.fixture
def world():
    """A customer whose role views an order's keywords, and an order of another customer."""
    setting = Setting.objects.get(purpose='wc:model', parent_model='order')
    config = dict(setting.config)
    block = access.model_access('order')['customer']
    config['access'] = {**config['access'], 'roles': {
        **config['access']['roles'], 'customer': {**block, 'view': list(block['view']) + ['refs.keywords']}}}
    setting.config = config
    setting.save()
    access.clear_cache()
    mine = OrgBase.objects.create(company='Acme', org_type='customer', security_level=1)
    theirs = OrgBase.objects.create(company='Globex', org_type='customer', security_level=1)
    me = Contact.objects.create(email='buyer@acme.example', role='customer', customer_id=mine.pk,
                                security_level=1)
    admin = Contact.objects.create(email='admin@seller.example', role='admin')
    own = Order.objects.create(customer_id=mine.pk, security_level=1, refs={'keywords': ['plum']})
    other = Order.objects.create(customer_id=theirs.pk, security_level=1, refs={'keywords': ['quince']})
    yield {'me': me, 'admin': admin, 'own': own, 'other': other}
    access.clear_cache()


def _found(user, word):
    client = APIClient()
    client.force_authenticate(user=user)
    response = wcapi_get(client, {'model_name': 'order', 'q': word})
    assert response.status_code == 200, response.json()
    return {row['id'] for row in response.json()['data']['results']}


def test_a_keyword_finds_no_row_outside_the_callers_scope(world):
    assert _found(world['me'], 'quince') == set()
    assert _found(world['me'], 'plum') == {world['own'].pk}


def test_a_keyword_finds_no_row_above_the_callers_level(world):
    Order.objects.filter(pk=world['own'].pk).update(security_level=0)      # unpublished
    assert _found(world['me'], 'plum') == set()


def test_an_admin_still_finds_every_order_by_keyword(world):
    assert _found(world['admin'], 'quince') == {world['other'].pk}
    assert _found(world['admin'], 'plum') == {world['own'].pk}
