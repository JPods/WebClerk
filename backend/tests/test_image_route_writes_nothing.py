"""The anonymous image route writes nothing and serves item images only (security audit M5,
Bill 2026-11-29).

It wrote metadata.images onto a record of any model, found by ida, outside the door; it told
anyone whether a record with that ida existed; and it had the server fetch from the image
libraries with path parts the caller chose. Now: item only; no record is written; an ida that
names no item gets the same placeholder as an item with no image, and no library is asked; the
library URL quotes its parts and redirects are not followed.
"""
from unittest import mock

import pytest
from django.test import Client

pytestmark = pytest.mark.django_db


@pytest.fixture
def item(tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    from apps.core.models import Setting
    from apps.products.models import Item
    # A visitor is shown a published item's picture while the public catalogue is on (Q645).
    company = Setting.objects.get(purpose='wc:company_profile')
    company.config = {**(company.config or {}), 'webserving': {'public_search': True}}
    company.save()
    return Item.objects.create(name='Widget', ida='W-1', metadata={'keep': 1}, security_level=1)


def _library():
    from apps.sync.models import Connection
    return Connection.objects.create(name='Lib', type='api', status='active', purpose='image-library',
                                     config={'base_url': 'https://lib.example/images'})


def _png_response():
    resp = mock.Mock(status_code=200, headers={'content-type': 'image/png'}, content=b'\x89PNG img')
    return resp


def test_no_record_is_written(item):
    _library()
    item.refresh_from_db()
    before = (item.metadata, item.version, item.dt_modified)
    with mock.patch('requests.get', return_value=_png_response()):
        response = Client().get('/wcapi/_image/item/W-1/tn.jpg')
    assert response.status_code == 200 and response['X-Image-Source'].startswith('remote')
    item.refresh_from_db()
    assert (item.metadata, item.version, item.dt_modified) == before
    assert 'images' not in item.metadata or item.metadata['images'] == before[0].get('images')


@pytest.mark.parametrize('model', ['contact', 'customer', 'invoice', 'setting'])
def test_only_items(item, model):
    assert Client().get(f'/wcapi/_image/{model}/W-1/tn.jpg').status_code == 404


def test_an_unknown_ida_looks_like_an_item_without_an_image_and_asks_no_library(item):
    _library()
    with mock.patch('requests.get') as get:
        unknown = Client().get('/wcapi/_image/item/NO-SUCH/tn.jpg')
    assert not get.called
    assert unknown.status_code == 200 and unknown['X-Image-Source'] == 'placeholder'


def test_the_library_url_quotes_the_ida_and_follows_no_redirect(item):
    from apps.products.models import Item
    Item.objects.create(name='Odd', ida='A B?x', security_level=1)
    _library()
    with mock.patch('requests.get', return_value=_png_response()) as get:
        Client().get('/wcapi/_image/item/A%20B%3Fx/md.jpg')
    url = get.call_args.args[0]
    assert url == 'https://lib.example/images/item/A%20B%3Fx/md.jpg'
    assert get.call_args.kwargs.get('allow_redirects') is False


@pytest.mark.parametrize('address', ['/wcapi/_image/item/W-1/<b>marker', '/wcapi/_image/<b>marker/W-1/tn.jpg'])
def test_a_refusal_that_repeats_the_address_is_plain_text(address):
    response = Client().get(address)
    assert response.status_code == 404 and '<b>marker' in response.content.decode()
    assert response['Content-Type'].startswith('text/plain') and response['X-Content-Type-Options'] == 'nosniff'
