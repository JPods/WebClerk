"""The public catalogue ships switched off (Bill, 2026-12-25, Q645), and one switch shuts all of
it: the company profile's ``config.webserving.public_search``. Off or missing, a visitor with no
login is refused the items and is shown no item's picture. On, they read published, active items,
the public fields only, and see those items' pictures; an unpublished item's picture is never a
stranger's (review of fix/w7, D1 and D3)."""
import pytest
from django.test import Client
from rest_framework.test import APIClient

from apps.core.models import Contact, Setting
from apps.core.services import access
from apps.core.services.company_profile import public_catalogue_on
from apps.products.models import Item
from tests.utils import sign_in

pytestmark = pytest.mark.django_db

PICTURE = b'\xff\xd8\xff a picture \xff\xd9'


def _switch(value):
    company = Setting.objects.get(purpose='wc:company_profile')
    config = {k: v for k, v in (company.config or {}).items() if k != 'webserving'}
    if value is not None:
        config['webserving'] = {'public_search': value}
    company.config = config
    company.save()


@pytest.fixture
def items(tmp_path, settings):
    """A published, an unpublished and a retired item, each with a picture on disk."""
    settings.MEDIA_ROOT = tmp_path
    from apps.core.services import resolve_image
    common = {'price': {'retail': 20.0, 'wholesale': 12.0, 'currency': 'USD'}, 'cost': {'unit': 7.0}}
    Item.objects.create(ida='PUB-1', sku='PUB-1', name='Published widget', security_level=access.PUBLIC_LEVEL, **common)
    Item.objects.create(ida='HID-1', sku='HID-1', name='Unpublished widget', security_level=0, **common)
    Item.objects.create(ida='OLD-1', sku='OLD-1', name='Retired widget', security_level=access.PUBLIC_LEVEL,
                        is_active=False, **common)
    for ida in ('PUB-1', 'HID-1', 'OLD-1'):
        resolve_image._cache_locally('item', ida, 'tn.jpg', PICTURE)


def _picture(client, ida):
    answer = client.get(f'/wcapi/_image/item/{ida}/tn.jpg')
    assert answer.status_code == 200
    return answer['X-Image-Source'], answer.content


@pytest.mark.parametrize('value', [None, False, 'true', 1, {}])
def test_off_or_missing_a_stranger_is_refused_the_items(items, value):
    _switch(value)
    assert public_catalogue_on() is False
    for path in ('/wcapi/item/', f'/wcapi/item/{Item.objects.get(ida="PUB-1").pk}/', '/wcapi/item/?search=widget'):
        answer = APIClient().get(path)
        assert answer.status_code == 401, path
        assert b'widget' not in answer.content


def test_off_a_stranger_is_shown_no_items_picture(items):
    _switch(False)
    nobody = _picture(Client(), 'NO-SUCH-1')
    assert nobody[0] == 'placeholder'
    for ida in ('PUB-1', 'HID-1', 'OLD-1'):
        source, content = _picture(Client(), ida)
        assert source == 'placeholder' and PICTURE not in content


def test_on_a_stranger_reads_published_items_and_public_fields_only(items):
    _switch(True)
    page = APIClient().get('/wcapi/item/').json()['data']
    assert [r['ida'] for r in page['results']] == ['PUB-1']
    [row] = page['results']
    assert row['price'] == {'retail': 20.0, 'currency': 'USD'} and 'cost' not in row
    hidden = Item.objects.get(ida='HID-1')
    assert APIClient().get(f'/wcapi/item/{hidden.pk}/').json()['data']['record'] is None


def test_on_a_stranger_sees_a_published_items_picture_and_no_other(items):
    _switch(True)
    assert _picture(Client(), 'PUB-1') == ('local', PICTURE)
    for ida in ('HID-1', 'OLD-1', 'NO-SUCH-1'):
        source, content = _picture(Client(), ida)
        assert source == 'placeholder' and PICTURE not in content


def test_an_unpublished_item_asks_no_library_for_a_stranger(items, monkeypatch):
    from apps.core.services import resolve_image
    _switch(True)
    asked = []
    monkeypatch.setattr(resolve_image, '_check_local', lambda *a: None)
    monkeypatch.setattr(resolve_image, '_check_remote_library', lambda *a: asked.append(a))
    _picture(Client(), 'HID-1')
    assert asked == []


@pytest.mark.parametrize('value', [False, True])
def test_staff_see_an_unpublished_items_picture_by_their_token_whatever_the_switch(items, value):
    _switch(value)
    admin = sign_in(Client(), Contact.objects.create(email='pictures@example.com', role='admin'))
    assert _picture(admin, 'HID-1') == ('local', PICTURE)
    answer = admin.get('/wcapi/_image/item/HID-1/tn.jpg')
    assert answer['Cache-Control'].startswith('private') and 'Authorization' in answer['Vary']
