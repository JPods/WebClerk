"""serial.site: where a unit is, with its position and its structure (Bill, 2026-12-11)."""
import re
import typing
from pathlib import Path

import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from common.schemas.record_aspects import SerialGeo, SerialSite

TS = Path(__file__).resolve().parents[2] / 'frontend/src/apps/products/types/serialTypes.ts'
GEO = {'lat': 44.8549, 'lng': -93.2422, 'altitude': 259.4, 'accuracy': 3.5, 'dt': 1796947200000}


def _ts_type(annotation) -> str:
    args = [a for a in typing.get_args(annotation) if a is not type(None)]
    nullable = bool(args)
    base = args[0] if args else annotation
    name = {int: 'number', float: 'number', str: 'string', bool: 'boolean'}.get(base, base.__name__)
    return name + (' | null' if nullable else '')


@pytest.mark.parametrize('cls', [SerialGeo, SerialSite])
def test_the_screens_type_is_the_schema(cls):
    body = re.search(r'export interface %s \{\n(.*?)\n\}' % cls.__name__, TS.read_text(), re.S).group(1)
    screens = dict(re.findall(r'^  (\w+)\?: ([^;]+);', body, re.M))
    assert screens == {name: _ts_type(f.annotation) for name, f in cls.model_fields.items()}


def test_the_new_paths_are_leaves_a_role_can_be_granted():
    from apps.core.services.field_leaves import is_leaf
    for path in ('site.geo.lat', 'site.geo.lng', 'site.geo.altitude', 'site.geo.accuracy', 'site.geo.dt', 'site.structure_uuid'):
        assert is_leaf('serial', path), path


def test_the_migration_gives_the_paths_to_at_all_and_not_to_the_portal(db):
    """What an existing company has after migrating: '@all' carries the new paths; a portal role does not."""
    from apps.core.models.setting import Setting
    access = Setting.objects.get(purpose='wc:model', parent_model='serial').config['access']
    new = {'site.geo.lat', 'site.geo.lng', 'site.geo.altitude', 'site.geo.accuracy', 'site.geo.dt', 'site.structure_uuid'}
    assert new <= set(access['sets']['all'])
    for role in ('customer', 'buyer', 'assignee'):
        assert not new & set((access['roles'].get(role) or {}).get('view') or []), role


@pytest.fixture
def unit(db):
    from tests.test_order_commands import _grant
    from apps.products.models import Item, Serial
    _grant('serial', 'warehouse', {'view': ['@all'], 'edit': ['@all'], 'scope': {}, 'create': True})
    item = Item.objects.create(name='Column', ida='COL-1')
    return Serial.objects.create(item_id=item.pk, item_ida=item.ida, serial_ida='COL-0001', status='available',
                                 security_level=1)


def _crew():
    client = APIClient()
    client.force_authenticate(user=Contact.objects.create(email='crew@example.com', role='warehouse'))
    return client


def test_a_crew_member_saves_a_position_and_reads_it_back(unit):
    client = _crew()
    r = client.put(f'/wcapi/serial/{unit.pk}/', {'site': {'geo': GEO, 'structure_uuid': 'a1b2c3d4e5f6'}}, format='json')
    assert r.status_code == 200, r.content
    unit.refresh_from_db()
    assert unit.site['geo'] == GEO and unit.site['structure_uuid'] == 'a1b2c3d4e5f6'
    r = client.get(f'/wcapi/serial/{unit.pk}/')
    assert r.status_code == 200, r.content
    record = r.json()['data'].get('record', r.json()['data'])
    assert record['site']['geo'] == GEO and record['site']['structure_uuid'] == 'a1b2c3d4e5f6'


def test_a_sale_keeps_the_position_and_a_return_clears_it(unit):
    from apps.orgs.models import Customer
    from apps.products.services.serial.serial_lifecycle import assign_serial_on_ship, return_serial
    city = Customer.objects.create(company='City of Bloomington')
    unit.site = {'warehouse_id': 1, 'bin': 'A-3', 'geo': GEO, 'structure_uuid': 'a1b2c3d4e5f6'}
    unit.save()
    assign_serial_on_ship(unit.pk, city.pk)
    unit.refresh_from_db()
    assert unit.site == {'geo': GEO, 'structure_uuid': 'a1b2c3d4e5f6', 'customer_id': city.pk}
    return_serial(unit.pk, return_to_warehouse_id=1)
    unit.refresh_from_db()
    assert unit.site == {'warehouse_id': 1}
