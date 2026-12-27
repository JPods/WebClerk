"""serial~assign: the customer places the unit with their own customer (Bill, 2026-12-01)."""
from datetime import datetime, timedelta, timezone

import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact

pytestmark = pytest.mark.django_db


def _ms(when):
    return int(when.timestamp() * 1000)


def _when(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc)


@pytest.fixture(autouse=True)
def operations_work_serials():
    from tests.test_order_commands import _grant
    _grant('serial', 'warehouse', {'view': ['@all'], 'edit': ['@all'], 'scope': {}, 'create': True})


@pytest.fixture
def unit():
    from apps.orgs.models import Customer
    from apps.products.models import Item, Serial
    customer = Customer.objects.create(company='Riverside')
    item = Item.objects.create(name='Pump', ida='PUMP-2')
    sold = datetime.now(timezone.utc) - timedelta(days=30)
    by = sold + timedelta(days=90)
    serial = Serial.objects.create(item_id=item.pk, item_ida=item.ida, serial_ida='SN-200', status='issued',
                                   security_level=1,
                                   warranty={'days': 365, 'dt_start': _ms(by),
                                             'dt_end': _ms(by + timedelta(days=365)),
                                             'started_by': 'shelf-life',
                                             'shelf_life': {'days': 90, 'dt_start': _ms(sold),
                                                            'dt_end': _ms(by)}})
    serial.set_sale_links(customer=customer.pk)
    serial.save()
    return serial, customer


def _client(**fields):
    import uuid
    user = Contact.objects.create(email=f'u-{uuid.uuid4().hex[:8]}@example.com', **fields)
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _assign(client, serial, **body):
    return client.post(f'/wcapi/serial/{serial.pk}/assign/', body, format='json')


def test_the_customer_places_the_unit_in_the_portal_and_the_warranty_starts(unit):
    serial, customer = unit
    response = _assign(_client(role='customer', customer_id=customer.pk), serial,
                       email='owner@example.com', name_first='Olive', name_last='Owner')
    assert response.status_code == 200, response.content
    result = response.json()['data']['result']
    contact = Contact.objects.get(email='owner@example.com')     # made here; the answer does not name it
    assert result['warranty_started'] and 'contact_id' not in result
    assert contact.customer_id is None and not contact.is_employee
    assert [l['id'] for l in contact.refs['links']['customer']] == [customer.pk]
    serial.refresh_from_db()
    assert [l['id'] for l in serial.refs['links']['contact']] == [contact.pk]
    assert serial.site['contact_id'] == contact.pk and serial.site['contact'] == 'Olive Owner'
    start = _when(serial.warranty['dt_start'])
    assert datetime.now(timezone.utc) - start < timedelta(minutes=5) and serial.warranty['started_by'] == 'assign'
    assert _when(serial.warranty['dt_end']) - start == timedelta(days=365)
    assert any('serial~assign' in c['mgs'] for c in serial.comments['process'])


def test_a_second_placement_does_not_restart_the_warranty(unit):
    serial, customer = unit
    client = _client(role='customer', customer_id=customer.pk)
    _assign(client, serial, email='first@example.com')
    serial.refresh_from_db()
    start = serial.warranty['dt_start']
    result = _assign(client, serial, email='second@example.com').json()['data']['result']
    serial.refresh_from_db()
    assert result['warranty_started'] is False and serial.warranty['dt_start'] == start
    assert len(serial.refs['links']['contact']) == 1


def test_another_customers_portal_person_does_not_find_the_unit(unit):
    from apps.orgs.models import Customer
    serial, _ = unit
    other = Customer.objects.create(company='Other Co')
    response = _assign(_client(role='customer', customer_id=other.pk), serial, email='x@example.com')
    assert response.status_code == 404
    serial.refresh_from_db()
    assert not (serial.refs['links'].get('contact'))


def test_the_unit_is_not_placed_with_one_of_our_people(unit):
    serial, customer = unit
    ours = Contact.objects.create(email='staff@example.com', role='warehouse', is_employee=True)
    response = _assign(_client(role='warehouse'), serial, email='staff@example.com')
    assert response.status_code == 409 and 'not_a_customer_contact' in str(response.content)
    # A portal person is not told the address is one of ours (tests/test_serial_assign_tells_nothing.py):
    # the unit is not attached to it either.
    portal = _assign(_client(role='customer', customer_id=customer.pk), serial, email='staff@example.com')
    assert portal.status_code == 200, portal.content
    serial.refresh_from_db()
    assert not serial.refs['links'].get('contact') and ours.pk != serial.site.get('contact_id')


def test_staff_place_a_unit_by_contact_id_and_a_portal_person_cannot(unit):
    serial, customer = unit
    person = Contact.objects.create(email='known@example.com', attention='Known Person')
    portal = _assign(_client(role='customer', customer_id=customer.pk), serial, contact_id=person.pk)
    assert portal.status_code == 400 and 'contact_required' in str(portal.content)
    staff = _assign(_client(role='warehouse'), serial, contact_id=person.pk)
    assert staff.status_code == 200 and staff.json()['data']['result']['contact_id'] == person.pk


def test_a_unit_in_stock_is_not_placed(unit):
    serial, _ = unit
    type(serial).objects.filter(pk=serial.pk).update(status='available')
    assert _assign(_client(role='warehouse'), serial, email='a@example.com').status_code == 409


def test_the_portal_person_reads_their_own_units_only(unit):
    from apps.orgs.models import Customer
    serial, customer = unit
    mine = _client(role='customer', customer_id=customer.pk).get('/wcapi/serial/')
    theirs = _client(role='customer', customer_id=Customer.objects.create(company='Other').pk).get('/wcapi/serial/')
    assert serial.pk in [r['id'] for r in mine.json()['data']['results']]
    row = next(r for r in mine.json()['data']['results'] if r['id'] == serial.pk)
    assert 'refs' not in row and 'config' not in row and 'comments' not in row
    assert serial.pk not in [r['id'] for r in (theirs.json().get('data') or {}).get('results', [])]


def test_a_cash_category_kept_as_a_list_does_not_break_the_expense_account():
    """Cash paid out with a category and no payable takes the category's account, or the default."""
    from apps.accounts.services import journalize
    from apps.core.models import Setting
    setting = Setting.objects.filter(purpose='wc:model', parent_model='cash').first()
    if setting is None:
        pytest.skip('no cash model setting in this data set')
    config = dict(setting.config or {})
    lists = dict(config.get('selectlists') or {})
    lists['category'] = [{'label': 'Refund', 'value': 'refund'},
                         {'label': 'Allowance', 'value': 'allowance', 'gl_account': '4910-sales_returns'}]
    config['selectlists'] = lists
    Setting.objects.filter(pk=setting.pk).update(config=config)
    assert journalize._get_category_gl('allowance') == '4910-sales_returns'
    try:
        default = journalize._get_category_gl('refund')
    except Exception as exc:                       # no default_expense role in a bare test chart
        assert 'default_expense' in str(exc) or 'role' in str(exc).lower()
    else:
        assert default


def test_a_placement_after_the_shelf_life_changes_no_date(unit):
    serial, customer = unit
    late = dict(serial.warranty)
    late['shelf_life'] = {**late['shelf_life'], 'dt_end': _ms(datetime.now(timezone.utc) - timedelta(days=1))}
    type(serial).objects.filter(pk=serial.pk).update(warranty=late)
    result = _assign(_client(role='customer', customer_id=customer.pk), serial, email='late@example.com').json()['data']['result']
    serial.refresh_from_db()
    assert result['warranty_started'] is False and serial.warranty['dt_start'] == late['dt_start']
    assert serial.refs['links']['contact']


def test_issue_writes_the_shelf_life_and_twelve_months_is_a_year():
    from apps.orgs.models import Customer
    from apps.products.models import Item, Serial
    customer = Customer.objects.create(company='Riverside')
    item = Item.objects.create(name='Pump', ida='PUMP-3')
    serial = Serial.objects.create(item_id=item.pk, item_ida=item.ida, serial_ida='SN-300', status='available', security_level=1)
    response = _client(role='warehouse').post(f'/wcapi/serial/{serial.pk}/issue/', {'customer_id': customer.pk}, format='json')
    assert response.status_code == 200, response.content
    serial.refresh_from_db()
    w = serial.warranty
    shelf = w['shelf_life']
    sold, start, end = (_when(x) for x in (shelf['dt_start'], w['dt_start'], w['dt_end']))
    assert w['days'] == 365 and shelf['days'] == 90 and w['started_by'] == 'shelf-life'
    assert start - sold == timedelta(days=90) and end - start == timedelta(days=365) and shelf['dt_end'] == w['dt_start']
    assert set(shelf) == {'days', 'dt_start', 'dt_end'}


def test_a_shelf_life_stored_as_text_is_refused_by_name(unit):
    serial, customer = unit
    warranty = {**serial.warranty, 'shelf_life': {'days': 90, 'dt_end': '2027-01-01'}}
    type(serial).objects.filter(pk=serial.pk).update(warranty=warranty)
    response = _assign(_client(role='customer', customer_id=customer.pk), serial, email='olive2@example.com')
    assert response.status_code == 409 and 'warranty.shelf_life.dt_end' in response.json()['message']
