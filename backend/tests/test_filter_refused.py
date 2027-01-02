"""A filter the server cannot apply is refused with its reason (2026-12-20). Cash filtered by
customer answered with every record: the error was caught and the whole list returned."""
import pytest
from django.db import connection

from apps.core.models import Contact, Setting
from apps.transactions.models import Cash
from tests.helpers.auth import make_authenticated_client

pytestmark = pytest.mark.django_db


@pytest.fixture
def client():
    return make_authenticated_client()


def _names(client, **params):
    reply = client.get('/wcapi/contact/', {'email__endswith': '@f.test', **params})
    assert reply.status_code == 200, reply.content
    return sorted(r['name_first'] for r in reply.json()['data']['results'])


@pytest.fixture
def people():
    for name, status, source in (('Ann', 'open', 'web-form'), ('Bob', 'reopened', None), ('Cy', 'closed', 'mail')):
        Contact.objects.create(email=f'{name}@f.test', name_first=name, status=status,
                               metadata={'source': source} if source else {})


def test_digits_are_matched_as_they_were_typed(client):
    for amount in (96.70, 24.19, 5.00):
        Cash.objects.create(type='cash-in', amount=amount)
    assert client.get('/wcapi/cash/', {'amount__icontains': '9'}).json()['data']['total'] == 2
    assert client.get('/wcapi/cash/', {'amount__icontains': '96.70'}).json()['data']['total'] == 1


@pytest.mark.parametrize('model,key,value', [
    ('cash', 'customer', 'zzz'), ('cash', 'customer__gte', 'x'), ('cash', 'amount', 'abc'),
    ('invoice', 'dt_created__gte', 'abc'), ('cash', 'exclude__amount', 'abc')])
def test_one_that_cannot_be_applied_is_refused_by_name(client, model, key, value):
    reply = client.get(f'/wcapi/{model}/', {key: value})
    assert reply.status_code == 400, reply.content
    body = reply.json()
    assert body['error']['code'] == 'refused_filter'
    assert f'{key}={value}' in body['message']


def test_text_typed_under_a_link_column_matches_the_linked_id(client):
    from apps.orgs.models import Customer
    one, two = Customer.objects.create(company='A'), Customer.objects.create(company='B')
    mine = Cash.objects.create(customer=one, amount=1)
    Cash.objects.create(customer=two, amount=2)
    got = client.get('/wcapi/cash/', {'customer__icontains': str(one.pk)}).json()['data']
    assert mine.pk in [r['id'] for r in got['results']] and got['total'] == \
        sum(str(one.pk) in str(pk) for pk in (one.pk, two.pk))
    assert client.get('/wcapi/cash/', {'customer__icontains': 'zzz'}).json()['data']['total'] == 0


def test_contains_and_not_contains(client, people):
    assert _names(client, status__icontains='open') == ['Ann', 'Bob']
    assert _names(client, exclude__status__icontains='open') == ['Cy']
    assert _names(client, status__ne='open') == ['Bob', 'Cy']


def test_not_contains_keeps_a_record_without_the_value(client, people):
    assert _names(client, metadata__source__icontains='web') == ['Ann']
    assert _names(client, exclude__metadata__source__icontains='web') == ['Bob', 'Cy']


def test_an_unknown_one_is_named_as_it_was_asked(client):
    reply = client.get('/wcapi/cash/', {'exclude__nope__icontains': 'x'})
    assert reply.status_code == 400 and 'exclude__nope__icontains' in reply.json()['message']


@pytest.fixture
def view():
    with connection.cursor() as cursor:
        cursor.execute("CREATE VIEW filter_probe AS SELECT * FROM (VALUES (1, 'Call Ann', 5), "
                       "(2, '50% off', 6), (3, NULL, 7)) AS t(id, title, impact)")
    Setting.objects.filter(ida='wc-views').delete()
    setting = Setting(ida='wc-views', name='views', purpose='system', is_active=True,
                      config={'views': {'filter_probe': {'columns': [{'field': 'title'}]}}})
    setting._setting_create_authorized = True
    setting.save()


@pytest.mark.parametrize('params,ids', [
    ({'title__icontains': 'ann'}, [1]), ({'title__icontains': '%'}, [2]), ({'impact__icontains': '7'}, [3]),
    ({'exclude__title__icontains': 'ann'}, [2, 3]), ({'impact__gte': '6'}, [2, 3]), ({'id__in': '1,3'}, [1, 3]),
    ({'title__exact': '50% off'}, [2]), ({'title': 'Call Ann'}, [1])])
def test_a_database_view_takes_them_too(client, view, params, ids):
    reply = client.get('/wcapi/_view/', {'view': 'filter_probe', **params})
    assert reply.status_code == 200, reply.content
    assert [r['id'] for r in reply.json()['data']['results']] == ids


@pytest.mark.parametrize('key,value,code', [
    ('nope', '1', 'unknown_filter'), ('title__regex', 'a', 'unknown_filter'), ('impact__gte', 'abc', 'refused_filter')])
def test_a_database_view_refuses_the_rest(client, view, key, value, code):
    reply = client.get('/wcapi/_view/', {'view': 'filter_probe', key: value})
    assert reply.status_code == 400, reply.content
    assert reply.json()['error']['code'] == code and reply.json()['message']


def test_a_persons_open_actions_are_those_they_are_among_the_people_of(client):
    """Alice's My Actions (2027-01-01) showed the first 20 of everyone's Backlog."""
    from apps.core.models import Action
    me, other = (Contact.objects.create(email=f'{n}@f.test', name_first=n) for n in ('Me', 'Other'))

    def action(title, people, status='open'):
        return Action.objects.create(action={'en': title}, status=status, assigned_to=[{'id': p.pk} for p in people]).pk

    first, second, no_status = action('1', [me]), action('2', [other, me]), action('3', [me], None)
    action('4', [other])
    action('5', [me], 'complete')
    action('6', [me], 'canceled')
    action('7', [])
    got = client.get('/wcapi/action/', {'assigned_to__contains': f'[{{"id": {me.pk}}}]',
                                        'exclude__status__in': 'complete,canceled', 'limit': 2}).json()['data']
    assert got['total'] == 3 and len(got['results']) == 2
    every = client.get('/wcapi/action/', {'assigned_to__contains': f'[{{"id": {me.pk}}}]',
                                          'exclude__status__in': 'complete,canceled'}).json()['data']['results']
    assert {r['id'] for r in every} == {first, second, no_status}


@pytest.mark.parametrize('value', ['', '[]', '{}', '8', 'Ann', '[{"id": '])
def test_a_json_column_contains_a_list_or_an_object_and_nothing_else(client, value):
    reply = client.get('/wcapi/action/', {'assigned_to__contains': value})
    assert reply.status_code == 400, reply.content
    assert reply.json()['error']['code'] == 'unknown_filter'
