"""A received bundle may carry vendors and manufacturers (Bill, 2026-12-26, Q689: "yes"): held to the
Connection's role like every other row, and named by an item of the same file."""
import uuid

import pytest

from apps.core.models import Action
from apps.orgs.models import Manufacturer, Vendor
from apps.products.models import Item
from apps.sync.models import Bundle, Connection
from apps.sync.services import bundle_import
from tests.test_bundle_rows_are_held import _boss, _cmd, _grant, agents  # noqa: F401
from tests.test_what_a_connection_may_not_write_is_left_out import _approved

pytestmark = pytest.mark.django_db


def _catalog(*, makes_vendors=True):
    from apps.core.services import access
    for model in ('vendor', 'manufacturer'):
        _grant(model, 'sales', {'view': ['id', 'uuid', 'company'], 'edit': ['company'], 'scope': {},
                                'create': makes_vendors or model != 'vendor'})
    _grant('item', 'sales', {'view': ['id', 'uuid', 'name', 'sku', 'vendor_id', 'manufacturer_id'],
                     'edit': ['name', 'sku', 'vendor_id', 'manufacturer_id'],
                             'scope': {}, 'create': True})
    access.clear_cache()
    row = lambda model, **kw: {'model_name': model, 'uuid': str(uuid.uuid4()), **kw}  # noqa: E731
    maker, seller = row('manufacturer', company='zz Maker'), row('vendor', company='zz Seller')
    made = row('item', name='zz Made', sku='ZZ-M1', _points_to={'manufacturer': maker['uuid']})
    sold = row('item', name='zz Sold', sku='ZZ-V1', _points_to={'vendor': seller['uuid']})
    conn = Connection.objects.create(name='Catalogue', type='api', status='active', role='sales')
    return Bundle.objects.create(connection=conn, direction='pull', model_name='item',
                                 payload={'records': [maker, seller, made, sold]})


@pytest.fixture(autouse=True)
def _roles_as_they_were():
    yield
    from apps.core.services import access
    access.clear_cache()


def test_the_shared_check_is_given_both():
    assert {'orgs.Vendor', 'orgs.Manufacturer'} <= set(bundle_import.importable_labels())


def test_a_vendor_and_a_manufacturer_come_in_with_the_items_that_name_them(client, django_user_model):
    b = _catalog()
    shown, _b = _approved(client, django_user_model, b)
    assert [(r['model'], r['action'], r['fields'][-1]) for r in shown['rows'][:2]] == [
        ('manufacturer', 'new', 'company'), ('vendor', 'new', 'company')], shown
    assert shown['left_out'] == []

    status, result, body = _cmd(client, b, 'import')

    assert status == 200 and result['created'] == 4, body
    assert Item.objects.get(sku='ZZ-M1').manufacturer_id == Manufacturer.objects.get(company='zz Maker').pk
    assert Item.objects.get(sku='ZZ-V1').vendor_id == Vendor.objects.get(company='zz Seller').pk


def test_a_vendor_the_role_may_not_create_is_left_out_and_reported(client, django_user_model):
    b = _catalog(makes_vendors=False)
    shown, _b = _approved(client, django_user_model, b)
    assert [r['action'] for r in shown['rows']] == ['new', 'left_out', 'new', 'left_out'], shown
    assert shown['rows'][1]['reason'] == 'role sales may not create a vendor'
    assert 'names row 1, which is left out' in shown['rows'][3]['reason']

    status, result, body = _cmd(client, b, 'import')

    assert status == 200 and (result['created'], result['left_out_rows']) == (2, 2), body
    assert Manufacturer.objects.filter(company='zz Maker').exists() and not Vendor.objects.filter(company='zz Seller').exists()
    assert 'may not create a vendor' in Action.objects.get(pk=result['left_out_action_id']).description['en']
