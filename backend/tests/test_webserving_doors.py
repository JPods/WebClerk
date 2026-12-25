"""WebServing: the public catalogue search ships off; on, it shows a stranger published items and
public fields only, and calls no other store (Bill, 2026-12-25, Q645; D1-02, D2-06).

register/heartbeat/stats went 2026-11-29 (security audit M1).
"""
import socket
import uuid

import pytest
from django.urls import Resolver404, resolve
from rest_framework.test import APIClient

from apps.core.models import Setting
from apps.core.services import access
from apps.products.models import Item
from apps.webserving import urls, views
from apps.webserving.models import Company, SearchLog

pytestmark = pytest.mark.django_db(databases=['default', 'webserving'])

SEARCH = '/wcapi/webserving/search/'
HERE = {'q': 'widget', 'lat': '36.1', 'lng': '-95.9'}


def _switch(value):
    company = Setting.objects.get(purpose='wc:company_profile')
    company.config = {**company.config, 'webserving': {'public_search': value}}
    company.save()


@pytest.fixture
def items():
    common = {'price': {'retail': 20.0, 'wholesale': 12.0, 'currency': 'USD'}, 'cost': {'unit': 7.0}}
    Item.objects.create(ida='PUB-1', sku='PUB-1', name='Published widget',
                        security_level=access.PUBLIC_LEVEL, **common)
    Item.objects.create(ida='HID-1', sku='HID-1', name='Unpublished widget', security_level=0, **common)
    Item.objects.create(ida='OLD-1', sku='OLD-1', name='Retired widget',
                        security_level=access.PUBLIC_LEVEL, is_active=False, **common)


@pytest.fixture
def local_store():
    """The D2-06 case: a directory row addressed to this machine, beside a remote one."""
    token = uuid.uuid4().hex
    for ida, url in (('here', 'http://localhost:8000/wcapi'), ('there', 'https://store.example/wcapi')):
        Company.objects.create(ida=ida, name=f'{ida} store', city='Tulsa', latitude=36.1,
                               longitude=-95.9, api_url=url, athena_token=token)
    return token


@pytest.mark.parametrize('path', ['/wcapi/webserving/register/', '/wcapi/webserving/heartbeat/',
                                  '/wcapi/webserving/stats/'])
def test_the_dead_routes_are_gone(path):
    try:
        match = resolve(path)
    except Resolver404:
        return
    assert 'webserving' not in match.func.__module__


def test_every_webserving_route_is_behind_the_switch():
    assert urls.urlpatterns
    for route in urls.urlpatterns:
        assert issubclass(route.callback.view_class, views.PublicCatalogueView), route.pattern


def test_as_shipped_the_search_is_not_there(items, local_store):
    """No webserving section in the company profile: off."""
    assert 'webserving' not in Setting.objects.get(purpose='wc:company_profile').config
    assert APIClient().get(SEARCH, HERE).status_code == 404
    assert APIClient().options(SEARCH).status_code == 404
    assert APIClient().post(SEARCH, HERE, format='json').status_code == 404
    assert not SearchLog.objects.exists()


def test_with_no_company_profile_it_is_off():
    Setting.objects.filter(purpose='wc:company_profile').delete()
    assert APIClient().get(SEARCH, HERE).status_code == 404


@pytest.mark.parametrize('value', [False, None, 'false', 'true', 1])
def test_only_true_turns_it_on(items, value):
    _switch(value)
    assert APIClient().get(SEARCH, HERE).status_code == 404
    assert not SearchLog.objects.exists()


def test_turning_it_off_shuts_it_at_once(items):
    _switch(True)
    assert APIClient().get(SEARCH, HERE).status_code == 200
    # Written past the save signal, as another worker's save looks from this process.
    company = Setting.objects.get(purpose='wc:company_profile')
    Setting.objects.filter(pk=company.pk).update(
        config={**company.config, 'webserving': {'public_search': False}})
    assert APIClient().get(SEARCH, HERE).status_code == 404


def test_on_it_shows_published_active_items_and_public_fields(items):
    _switch(True)
    data = APIClient().get(SEARCH, HERE).json()['data']
    assert [i['ida'] for i in data['items']] == ['PUB-1'] and data['total'] == 1
    item = data['items'][0]
    assert item['price'] == {'retail': 20.0, 'currency': 'USD'}
    assert set(item) <= {leaf.split('.')[0] for leaf in access.PUBLIC_READ['item']}
    assert 'quantity' not in item and 'cost' not in item


def test_a_layout_does_not_choose_what_a_stranger_sees(items):
    _switch(True)
    setting = Setting.objects.get(purpose='wc:model', parent_model='item')
    layout = {'list': {'retail': {'columns': [{'field': 'cost.unit'}, {'field': 'quantity.on_hand'}]}}}
    setting.config = {**setting.config, 'layout': layout}
    setting.save()
    text = APIClient().get(SEARCH, HERE).content.decode()
    assert 'PUB-1' in text
    assert 'cost' not in text and 'on_hand' not in text


def test_it_calls_no_store_and_shows_none(items, local_store, monkeypatch):
    _switch(True)

    def no_lookup(host, *args, **kwargs):
        raise AssertionError(f'the search looked up {host}')
    client = APIClient()
    client.get(SEARCH, HERE)                     # connections open before the network is watched
    monkeypatch.setattr(socket, 'getaddrinfo', no_lookup)
    response = client.get(SEARCH, HERE)
    assert response.status_code == 200
    text = response.content.decode()
    assert [i['ida'] for i in response.json()['data']['items']] == ['PUB-1']
    for private in (local_store, 'localhost', 'store.example', 'here store'):
        assert private not in text


def test_on_each_search_is_logged(items):
    _switch(True)
    for _ in range(2):                           # the second row once failed on a blank ida
        APIClient().get(SEARCH, HERE)
    assert list(SearchLog.objects.values_list('query', 'results_count')) == [('widget', 1)] * 2


@pytest.mark.parametrize('params', [{'lat': '36', 'lng': '-95'}, {'q': 'widget'},
                                    {**HERE, 'lat': 'nan'}, {**HERE, 'lng': '500'}])
def test_a_bad_search_is_told_what_is_missing(params):
    _switch(True)
    response = APIClient().get(SEARCH, params)
    assert response.status_code == 400 and response.json()['error']['code'] == 'invalid_search'


# ── The cart (Q564, Q625): the server has no cart; an order needs a login ──

@pytest.mark.parametrize('model', ['order', 'quote', 'invoice', 'cash'])
def test_a_guest_cannot_complete_a_cart(model):
    from django.apps import apps
    before = apps.get_model('transactions', model).objects.count()
    response = APIClient().post(f'/wcapi/{model}/', {'status': 'planned', 'lines': []}, format='json')
    assert response.status_code in (401, 403)
    assert apps.get_model('transactions', model).objects.count() == before
