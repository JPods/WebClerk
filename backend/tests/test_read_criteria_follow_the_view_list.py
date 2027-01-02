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
    # terms and what the order cost us are in no customer list; status, ida, attention and totals.total are.
    first = Order.objects.create(customer_id=mine.pk, security_level=1, ida='SO-A1', terms='N30',
                                 attention='Pat', totals={'total': 10, 'cost': 4},
                                 refs={'keywords': ['plum']})
    second = Order.objects.create(customer_id=mine.pk, security_level=1, ida='SO-A2', terms='COD',
                                  attention='Lee', totals={'total': 900, 'cost': 400},
                                  refs={'keywords': ['pear']})
    other = Order.objects.create(customer_id=theirs.pk, security_level=1, ida='SO-B1', terms='COD',
                                 attention='Quince Sam', totals={'total': 5, 'cost': 2},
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
        assert 'terms' not in row and 'refs' not in row
        assert 'total' in row['totals'] and 'cost' not in row['totals']


@pytest.mark.parametrize('criteria', [
    {'totals__contains': '{"cost": 4}'},
    {'totals__contains': '{"total": 10, "cost": 4}'},
    {'exclude__totals__contains': '{"cost": 4}'},
    {'refs__contains': '{"keywords": ["plum"]}'},
    {'terms': 'COD'},
    {'terms__startswith': 'C'},
    {'exclude__terms': 'COD'},
    {'totals__cost__gte': 100},
    {'totals__cost': 4},
])
def test_a_filter_on_a_leaf_the_role_may_not_view_is_refused_by_name(world, criteria):
    response = wcapi_get(_client(world['me']), {'model_name': 'order', **criteria})
    _refused(response, next(iter(criteria)))


def test_a_filter_on_a_leaf_the_role_views_still_works(world):
    response = wcapi_get(_client(world['me']), {'model_name': 'order', 'attention': 'Pat'})
    assert _ids(response) == {world['first'].pk}


def test_a_filter_on_the_field_the_roles_scope_is_written_on_is_refused_like_any_hidden_leaf(world):
    assert 'customer_id' not in access.model_access('order')['customer']['view']
    response = wcapi_get(_client(world['me']), {'model_name': 'order',
                                                 'customer_id': world['mine'].pk})
    _refused(response, 'customer_id')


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
    assert _ids(wcapi_get(admin, {'model_name': 'order', 'totals__cost__gte': 100})) == {world['second'].pk}
    assert _ids(wcapi_get(admin, {'model_name': 'order', 'q': 'cod', 'search_fields': 'terms'})) == both_cod
    assert _ids(wcapi_get(admin, {'model_name': 'order', 'q': 'quince'})) == {world['other'].pk}
    rows = wcapi_get(admin, {'model_name': 'order', 'ordering': '-terms,ida'}).json()['data']['results']
    assert [r['ida'] for r in rows] == ['SO-A1', 'SO-A2', 'SO-B1']


# ── a name that is no field of the model (review change 5) ─────────────

@pytest.mark.parametrize('ordering, named', [('nosuch', 'nosuch'), ('-nosuch', 'nosuch'),
                                             ('ida,-nosuch', 'nosuch'), ('display_name', 'display_name')])
def test_an_ordering_that_names_no_column_is_refused_by_name_not_dropped(world, ordering, named):
    response = wcapi_get(_client(world['admin']), {'model_name': 'order', 'ordering': ordering})
    assert response.status_code == 400, response.json()
    assert response.json()['error'] == {'code': 'not_a_field',
                                        'details': {'model_name': 'order', 'fields': [named]}}
    assert named in response.json()['message']


def test_a_search_field_that_is_no_text_column_is_refused_by_name_not_dropped(world):
    for name in ('nosuch', 'totals'):
        response = wcapi_get(_client(world['admin']), {'model_name': 'order', 'q': 'cod',
                                                        'search_fields': f'terms,{name}'})
        assert response.status_code == 400, response.json()
        assert response.json()['error']['code'] == 'not_a_field'
        assert response.json()['error']['details']['fields'] == [name]


def test_a_search_that_cannot_be_run_does_not_answer_with_the_unsearched_list(world, monkeypatch):
    def broken(*args, **kwargs):
        raise ValueError('the database would not run it')
    monkeypatch.setattr('common.search_utils.build_fragment_query', broken)

    response = wcapi_get(_client(world['admin']), {'model_name': 'order', 'q': 'cod'})

    assert response.status_code == 400, response.json()
    assert response.json()['error']['code'] == 'search_failed'
    assert 'results' not in (response.json().get('data') or {})
