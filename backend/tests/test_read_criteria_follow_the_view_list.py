"""A caller chooses rows only by what the caller may read (S2-003).

Which rows a list answers with, and in what order, says something about the values they were
chosen by. So a filter, a search field and an ordering are taken only on leaves in the role's
view list, and anything else is refused by name.
"""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.services import access
from apps.orgs.models import OrgBase
from apps.transactions.models import Order
from tests.utils import wcapi_get

pytestmark = pytest.mark.django_db


def _client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.fixture
def world():
    mine = OrgBase.objects.create(company='Acme', org_type='customer', security_level=1)
    theirs = OrgBase.objects.create(company='Globex', org_type='customer', security_level=1)
    me = Contact.objects.create(email='buyer@acme.example', role='customer', customer_id=mine.pk,
                                security_level=1)
    admin = Contact.objects.create(email='admin@seller.example', role='admin')
    # terms and totals are in no customer list; status, ida and attention are.
    first = Order.objects.create(customer_id=mine.pk, security_level=1, ida='SO-A1', terms='N30',
                                 attention='Pat', totals={'total': 10},
                                 refs={'keywords': ['plum']})
    second = Order.objects.create(customer_id=mine.pk, security_level=1, ida='SO-A2', terms='COD',
                                  attention='Lee', totals={'total': 900},
                                  refs={'keywords': ['pear']})
    other = Order.objects.create(customer_id=theirs.pk, security_level=1, ida='SO-B1', terms='COD',
                                 attention='Quince Sam', totals={'total': 5},
                                 refs={'keywords': ['quince']})
    yield {'me': me, 'admin': admin, 'first': first, 'second': second, 'other': other,
           'mine': mine, 'theirs': theirs}
    access.clear_cache()


def _ids(response):
    assert response.status_code == 200, response.json()
    return {row['id'] for row in response.json()['data']['results']}


def _refused(response, *names):
    assert response.status_code == 400, response.json()
    error = response.json()['error']
    assert error['code'] == 'field_not_viewable'
    assert error['details']['fields'] == list(names)
    for name in names:
        assert name in response.json()['message']          # coached by name


def test_the_customer_list_does_not_show_what_these_tests_hide(world):
    rows = wcapi_get(_client(world['me']), {'model_name': 'order'}).json()['data']['results']
    assert {r['id'] for r in rows} == {world['first'].pk, world['second'].pk}
    for row in rows:
        assert 'terms' not in row and 'totals' not in row and 'refs' not in row


@pytest.mark.parametrize('criteria', [
    {'terms': 'COD'},
    {'terms__startswith': 'C'},
    {'exclude__terms': 'COD'},
    {'totals__total__gte': 100},
    {'totals__total': 10},
])
def test_a_filter_on_a_leaf_the_role_may_not_view_is_refused_by_name(world, criteria):
    response = wcapi_get(_client(world['me']), {'model_name': 'order', **criteria})
    _refused(response, next(iter(criteria)))


def test_a_filter_on_a_leaf_the_role_views_still_works(world):
    response = wcapi_get(_client(world['me']), {'model_name': 'order', 'attention': 'Pat'})
    assert _ids(response) == {world['first'].pk}


def test_a_filter_on_the_field_the_roles_scope_is_written_on_still_works(world):
    """customer_id is the customer's own scope: the door already chooses their rows by it."""
    assert 'customer_id' not in access.model_access('order')['customer']['view']
    response = wcapi_get(_client(world['me']), {'model_name': 'order',
                                                 'customer_id': world['mine'].pk})
    assert _ids(response) == {world['first'].pk, world['second'].pk}


@pytest.mark.parametrize('ordering', ['terms', '-terms', 'ida,-terms'])
def test_an_ordering_on_a_hidden_leaf_is_refused_by_name(world, ordering):
    response = wcapi_get(_client(world['me']), {'model_name': 'order', 'ordering': ordering})
    _refused(response, 'terms')


def test_an_ordering_on_a_viewed_leaf_still_works(world):
    response = wcapi_get(_client(world['me']), {'model_name': 'order', 'ordering': '-ida'})
    assert [r['ida'] for r in response.json()['data']['results']] == ['SO-A2', 'SO-A1']


def test_a_search_field_the_role_may_not_view_is_refused_by_name(world):
    response = wcapi_get(_client(world['me']), {'model_name': 'order', 'q': 'cod',
                                                 'search_fields': 'terms'})
    _refused(response, 'terms')


def test_a_keyword_does_not_match_inside_what_the_role_may_not_view(world):
    """terms and the keywords are searched for an admin, and not for the customer."""
    for word in ('cod', 'pear'):
        assert _ids(wcapi_get(_client(world['me']), {'model_name': 'order', 'q': word})) == set()
    assert _ids(wcapi_get(_client(world['me']), {'model_name': 'order', 'q': 'pat'})) == {world['first'].pk}


def test_the_password_column_is_never_filtered_or_ordered_on_by_anyone(world):
    for criteria in ({'password__startswith': 'pbkdf2'}, {'ordering': 'password'}):
        response = wcapi_get(_client(world['admin']), {'model_name': 'contact', **criteria})
        _refused(response, next(iter(criteria)) if 'ordering' not in criteria else 'password')


def test_an_admin_still_filters_orders_and_searches_on_every_leaf(world):
    admin = _client(world['admin'])
    both_cod = {world['second'].pk, world['other'].pk}
    assert _ids(wcapi_get(admin, {'model_name': 'order', 'terms': 'COD'})) == both_cod
    assert _ids(wcapi_get(admin, {'model_name': 'order', 'totals__total__gte': 100})) == {world['second'].pk}
    assert _ids(wcapi_get(admin, {'model_name': 'order', 'q': 'cod', 'search_fields': 'terms'})) == both_cod
    assert _ids(wcapi_get(admin, {'model_name': 'order', 'q': 'quince'})) == {world['other'].pk}
    rows = wcapi_get(admin, {'model_name': 'order', 'ordering': '-terms,ida'}).json()['data']['results']
    assert [r['ida'] for r in rows] == ['SO-A1', 'SO-A2', 'SO-B1']
