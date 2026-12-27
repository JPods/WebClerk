"""Carriers on Connections: each company's own keys, kept where no read shows them, used by the
server, and a refusal that says what to do when they are missing (Bill, 2026-12-26, Q612).
No test reaches a carrier: ``answers_with`` stands in for the one place that asks one."""
import base64
import importlib
import json
import secrets
from contextlib import contextmanager

import httpx
import pytest
from django.apps import apps
from django.contrib import admin
from django.core.management import call_command
from django.db import router
from django.urls import path

from apps.core.models import Contact, Setting
from apps.core.services import access, demo_bundle, secret_columns
from apps.core.services.door import Refused

from apps.sync.models import Bundle, Connection
from apps.sync.services.athena_auth import athena_token
from apps.sync.services.connections import credentials
from apps.transactions.services.fulfillment.carriers import base
from tests import command_roles
from tests.command_roles import shipped_access  # noqa: F401
from tests.utils import sign_in

pytestmark = pytest.mark.django_db
BOX = {'weight_lbs': 5, 'length_in': 10, 'width_in': 8, 'height_in': 4}
CODES = ('ups', 'fedex', 'usps', 'dhl', 'local')


@pytest.fixture
def carriers(db):
    idas = [f'conn-carrier-{c}' for c in CODES]
    call_command('seed_connections', only=','.join(idas), verbosity=0)
    return {c: Connection.objects.get(ida=f'conn-carrier-{c}') for c in CODES}


def answers_with(monkeypatch, answer):
    """answer(method, url, **kw) -> httpx.Response, in place of the network."""
    @contextmanager
    def stream(method, url, **kw):
        yield answer(method, url, **kw)
    monkeypatch.setattr(httpx, 'stream', stream)


@pytest.fixture
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError('a test reached for the network')
    answers_with(monkeypatch, refuse)


def _login(client, django_user_model, role='admin', **kw):
    return sign_in(client, django_user_model.objects.create_user(
        email=f'{role}@wc.test', password='x', username='', role=role, **kw))


def _post(client, conn, command, body=None):
    return client.post(f'/wcapi/connection/{conn.pk}/{command}/', body or {}, content_type='application/json')


def _rates(client, conn, **params):
    return client.post('/wcapi/_manage/', {'action': 'get_shipping_rates', 'params': {
        'connection_id': conn.pk, 'origin': {'zip_code': '10001', 'city': 'New York'},
        'destination': {'zip_code': '27601', 'city': 'Raleigh'}, 'packages': [BOX], **params}}, content_type='application/json')


def _give_keys(conn):
    """Made-up keys, new each run."""
    from apps.sync.services.connections import set_credentials
    values = {k.name: secrets.token_hex(12) for k in base.carrier_class(conn).keys}
    set_credentials(conn, values)
    conn.status = 'active'
    conn.save()
    return values


def test_five_stubs_with_no_keys_and_not_in_use(carriers):
    assert set(base.available_carriers()) == set(CODES)
    for code, conn in carriers.items():
        assert conn.status == 'draft'
        assert not any(credentials(conn).values())
        assert base.carrier_class(conn).carrier_code == code


def test_running_the_seed_again_changes_no_connection_that_is_there(carriers):
    """The owner's choices and the notes of who changed which key stay; what is missing is added."""
    conn = carriers['ups']
    _give_keys(conn)
    theirs = {'name': 'Our UPS', 'purpose': 'export', 'is_active': False, 'status': 'paused', 'rules': {'a': 1},
              'comments': {'process': [{'mgs': 'connection~keep_keys: client_secret changed'}]},
              'config': {'carrier_code': 'ups', 'settings': {'test_mode': False, 'label_format': 'zpl'}}}
    Connection.objects.filter(pk=conn.pk).update(**theirs)
    carriers['dhl'].delete()
    before = Connection.objects.filter(pk=conn.pk).values().get()
    call_command('seed_connections', only='conn-carrier-ups,conn-carrier-dhl', verbosity=0)
    assert Connection.objects.filter(pk=conn.pk).values().get() == before
    assert Connection.objects.get(ida='conn-carrier-dhl').config['carrier_code'] == 'dhl'


@pytest.mark.parametrize('extra', [{'is_superuser': True}, {}], ids=['superuser', 'plain admin'])
def test_an_admin_keeps_keys_and_no_read_shows_them(client, django_user_model, carriers, extra):
    boss, conn = _login(client, django_user_model, **extra), carriers['ups']
    secret = secrets.token_hex(24)
    answer = _post(boss, conn, 'keep_keys', {'keys': {'client_id': 'an-id', 'client_secret': secret}})
    assert answer.status_code == 200, answer.content
    conn.refresh_from_db()
    assert credentials(conn)['client_secret'] == secret
    shown = {k['name']: k['set'] for k in _post(boss, conn, 'keys').json()['data']['result']['keys']}
    assert shown == {'client_id': True, 'client_secret': True, 'account_number': False}
    read = boss.get(f'/wcapi/connection/{conn.pk}/').content.decode()
    assert secret not in answer.content.decode() + read + str(conn.comments) + str(conn.config)


def test_blank_leaves_a_key_and_null_removes_it(client, django_user_model, carriers):
    boss, conn = _login(client, django_user_model, is_superuser=True), carriers['fedex']
    had = _give_keys(conn)
    _post(boss, conn, 'keep_keys', {'keys': {'client_secret': ' ', 'account_number': None}})
    conn.refresh_from_db()
    assert credentials(conn)['client_secret'] == had['client_secret']
    assert credentials(conn)['account_number'] == ''


@pytest.mark.parametrize('role', [r for r in access.ROLES if r not in access.CONNECTION_KEY_ROLES])
def test_only_an_owner_or_an_admin_enters_keys_or_sees_which_are_set(shipped_access, carriers, role):
    _person, theirs = command_roles.login(role)
    for command, body in (('keep_keys', {'keys': {'client_id': 'x'}}), ('keys', {})):
        assert command_roles.run(theirs, 'connection', carriers['ups'].pk, command, body).status_code in (403, 404)
    carriers['ups'].refresh_from_db()
    assert credentials(carriers['ups'])['client_id'] == ''


def test_a_kept_key_is_readable_in_no_column(shipped_access, carriers):
    """Not on the Connection, where it is encrypted, nor in the log, a note, a pending or a package: every
    column of every table is looked at."""
    _person, boss = command_roles.login('admin')
    conn, secret = carriers['ups'], secrets.token_hex(24)
    typed = {'client_secret': secret}
    command_roles.result(command_roles.run(boss, 'connection', conn.pk, 'keep_keys', {'keys': typed}))
    held = [f'{m._meta.label}.{column}' for m in apps.get_models()
            if m._meta.managed and not m._meta.proxy and router.db_for_read(m) in (None, 'default')
            for row in m._base_manager.values() for column, value in row.items() if secret in str(value)]
    assert held == []
    conn.refresh_from_db()
    assert credentials(conn)['client_secret'] == secret
    packed = demo_bundle.export_rows('sync.Connection', set())
    assert conn.ida in [row['ida'] for row in packed] and secret not in str(packed)
    assert 'encryption' in secret_columns.withheld_columns(Connection)


def test_a_save_neither_shows_nor_replaces_the_keys(shipped_access, carriers):
    _person, boss = command_roles.login('admin')
    conn = carriers['ups']
    held = _give_keys(conn)
    answer = boss.patch(f'/wcapi/connection/{conn.pk}/', {
        'comment': 'ours', 'encryption': {'credentials': {'client_secret': 'other'}}}, format='json')
    assert not any(v in answer.content.decode() for v in held.values())
    conn.refresh_from_db()
    assert credentials(conn)['client_secret'] == held['client_secret']


def test_a_shipped_admin_sets_what_local_delivery_costs(shipped_access, carriers):
    _person, boss = command_roles.login('admin')
    conn = carriers['local']
    ours = {'base_charge': 7.5, 'charge_per_lb': 0.25, 'zip_codes': ['27601']}
    answer = boss.patch(f'/wcapi/connection/{conn.pk}/', {
        'status': 'active', 'config': {'local_delivery': ours}}, format='json')
    assert answer.status_code == 200, answer.content
    conn.refresh_from_db()
    assert (conn.status, conn.config['local_delivery']) == ('active', ours)
    assert conn.config['carrier_code'] == 'local'


def test_an_installed_connection_definition_learns_the_new_leaves(db):
    migration = importlib.import_module('apps.sync.migrations.0016_carrier_leaves')
    setting = Setting.objects.filter(purpose='wc:model', parent_model='connection').first() or Setting(
        purpose='wc:model', parent_model='connection', name='Connection')
    Setting.objects.filter(pk=setting.pk).delete()
    setting.pk, setting._state.adding, setting._setting_create_authorized = None, True, True
    setting.config = {'access': {'sets': {'all': ['name'], 'ours': ['name']}, 'roles': {}}}
    setting.save()
    for _again in range(2):
        migration.forward(apps, None)
        sets = Setting.objects.get(pk=setting.pk).config['access']['sets']
        assert sets == {'all': sorted(['name', *migration.NEW_LEAVES]), 'ours': ['name']}
    access.clear_cache()


@pytest.mark.parametrize('role', [r for r in access.ROLES if r not in ('superuser', 'admin')])
def test_only_an_owner_or_an_admin_changes_a_carriers_settings_or_status(shipped_access, carriers, role):
    """Bill, 2026-12-26, Q730: "owner and admin". At a level the role can see, so it is the save that is refused."""
    conn = carriers['ups']
    Connection.objects.filter(pk=conn.pk).update(security_level=1)
    before = Connection.objects.filter(pk=conn.pk).values().get()
    _person, theirs = command_roles.login(role)
    for change in ({'status': 'active'}, {'config': {'settings': {'test_mode': False}}}, {'is_active': False}):
        got = theirs.patch(f'/wcapi/connection/{conn.pk}/', change, format='json')
        assert got.status_code in (403, 404), (change, got.content)
    assert Connection.objects.filter(pk=conn.pk).values().get() == before


def test_an_owner_and_an_admin_change_them(shipped_access, carriers):
    conn = carriers['ups']
    for role, more in (('admin', {}), ('admin', {'is_superuser': True})):
        Connection.objects.filter(pk=conn.pk).update(status='draft')
        _person, boss = command_roles.login(role, **more)
        got = boss.patch(f'/wcapi/connection/{conn.pk}/', {
            'status': 'active', 'config': {'settings': {'test_mode': bool(more)}}}, format='json')
        assert got.status_code == 200, got.content
        conn.refresh_from_db()
        assert (conn.status, conn.config['settings']['test_mode']) == ('active', bool(more))


def test_a_copy_of_the_database_uses_no_carrier_key(client, django_user_model, carriers, no_network):
    conn = carriers['ups']
    _give_keys(conn)
    Connection.objects.filter(pk=conn.pk).update(owned_by='another / database')
    boss = _login(client, django_user_model, is_superuser=True)
    assert _rates(boss, conn).json()['error']['code'] == 'connection_not_owned'
    assert _post(boss, conn, 'keep_keys', {'keys': {'client_id': 'x'}}).status_code == 409


def test_a_key_the_carrier_does_not_take_is_refused_unrepeated(client, django_user_model, carriers):
    boss = _login(client, django_user_model, is_superuser=True)
    answer = _post(boss, carriers['ups'], 'keep_keys', {'keys': {'pasted-by-mistake': 'v'}})
    assert answer.status_code == 400 and 'pasted-by-mistake' not in answer.json()['message']


@pytest.mark.parametrize('code', ['ups', 'fedex', 'usps', 'dhl'])
def test_no_keys_is_a_refusal_that_says_what_to_do(client, django_user_model, carriers, no_network, code):
    conn = carriers[code]
    Connection.objects.filter(pk=conn.pk).update(status='active')
    answer = _rates(_login(client, django_user_model, is_superuser=True), conn)
    assert answer.status_code == 409
    assert conn.name in answer.json()['message'] and 'Workflow > Keys' in answer.json()['message']


def test_a_draft_with_keys_is_not_used(client, django_user_model, carriers, no_network):
    _give_keys(carriers['ups'])
    Connection.objects.filter(pk=carriers['ups'].pk).update(status='draft')
    answer = _rates(_login(client, django_user_model, is_superuser=True), carriers['ups'])
    assert answer.status_code == 409 and 'active' in answer.json()['message']


@pytest.mark.parametrize('code', ['ups', 'fedex', 'usps', 'dhl'])
@pytest.mark.parametrize('status', [401, 500, None], ids=['keys refused', 'carrier error', 'no answer'])
def test_a_failed_request_is_said_and_never_a_rate(client, django_user_model, carriers, monkeypatch, code, status):
    held = _give_keys(carriers[code])

    def answer(method, url, **kw):
        if status is None:
            raise httpx.ConnectTimeout('slow')
        return httpx.Response(status, text='bad ' + ' '.join(held.values()), request=httpx.Request(method, url))
    answers_with(monkeypatch, answer)
    got = _rates(_login(client, django_user_model, is_superuser=True), carriers[code])
    assert got.status_code == 502, got.content
    assert not any(v in got.content.decode() for v in held.values())


def test_local_delivery_charges_what_the_company_set(client, django_user_model, carriers, no_network):
    boss, conn = _login(client, django_user_model, is_superuser=True), carriers['local']
    conn.status = 'active'
    conn.save()
    unset = _rates(boss, conn)
    assert unset.status_code == 409 and 'base_charge' in unset.json()['message']
    conn.config['local_delivery'] = {'base_charge': 10, 'charge_per_lb': 0.5, 'zip_codes': ['27601']}
    conn.save()
    assert [r['total_cost'] for r in _rates(boss, conn).json()['data']['rates']] == [12.5]
    assert _rates(boss, conn, destination={'zip_code': '90210'}).json()['data']['rates'] == []


# ── What each carrier is sent and what is read back (names from the published specs, 2026-12-26) ──

def _carrier(conn):
    _give_keys(conn)
    return base.get_carrier(conn)


@pytest.fixture
def wire(monkeypatch):
    """Answers by the end of the address; keeps what was sent."""
    sent, answers = [], {'token': {'access_token': 't', 'expires_in': 3600}}

    def answer(method, url, **kw):
        body = next((v for k, v in answers.items() if url.endswith(k)), None)
        assert body is not None, f'unexpected {method} {url}'
        sent.append((method, url, kw.get('json')))
        return httpx.Response(200, json=body.pop(0) if isinstance(body, list) else body,
                              request=httpx.Request(method, url))
    answers_with(monkeypatch, answer)
    return sent, answers


HERE = base.Address(name='Us', street1='1 Main', city='New York', state='NY', zip_code='10001')
THERE = base.Address(name='Them', street1='2 Oak', city='Raleigh', state='NC', zip_code='27601')
ABROAD = base.Address(name='Sie', street1='3 Weg', city='Berlin', zip_code='10115', country='DE')
ONE = [base.Package(**BOX)]


def test_ups_rates(carriers, wire):
    sent, answers = wire
    answers['/api/rating/v2409/Shoptimeintransit'] = {'RateResponse': {'RatedShipment': [
        {'Service': {'Code': '01'}, 'TotalCharges': {'CurrencyCode': 'USD', 'MonetaryValue': '60.00'}},
        {'Service': {'Code': '02'}, 'TotalCharges': {}},
        {'Service': {'Code': '03'}, 'TotalCharges': {'CurrencyCode': 'USD', 'MonetaryValue': '15.20'},
         'NegotiatedRateCharges': {'TotalCharge': {'CurrencyCode': 'USD', 'MonetaryValue': '11.05'}},
         'TimeInTransit': {'ServiceSummary': {'GuaranteedIndicator': '', 'EstimatedArrival': {
             'BusinessDaysInTransit': '2', 'Arrival': {'Date': '20270106'}}}}}]}}
    rates = _carrier(carriers['ups']).rates(HERE, THERE, ONE)
    assert [(r.service_name, r.total_cost) for r in rates] == [('UPS Ground', 11.05), ('UPS Next Day Air', 60.0)]
    assert (rates[0].transit_days, rates[0].delivery_date, rates[0].guaranteed) == (2, '2027-01-06', True)
    assert sent[-1][1].startswith('https://wwwcie.ups.com/')         # the stub starts in test mode


def test_ups_label_and_void(carriers, wire):
    sent, answers = wire
    answers['/ship'] = {'ShipmentResponse': {'ShipmentResults': {
        'PackageResults': [{'TrackingNumber': '1Z999', 'ShippingLabel': {'GraphicImage': 'aGk='}}],
        'ShipmentCharges': {'TotalCharges': {'MonetaryValue': '15.20'}}}}}
    answers['/void/cancel/1Z999'] = {'VoidShipmentResponse': {'SummaryResult': {'Status': {'Code': '1'}}}}
    ups = _carrier(carriers['ups'])
    made = ups.create_shipment(HERE, THERE, ONE, '03')
    shipment = sent[-1][2]['ShipmentRequest']['Shipment']
    assert 'PaymentInformation' in shipment and 'Packaging' in shipment['Package'][0]
    assert 'PackagingType' not in shipment['Package'][0]
    assert (made.tracking_number, made.label_data, made.total_cost) == ('1Z999', b'hi', 15.2)
    assert ups.cancel_shipment('1Z999') is True


def test_a_label_the_carrier_does_not_make_is_refused(carriers, no_network):
    carriers['ups'].config['settings']['label_format'] = 'pdf'
    with pytest.raises(Refused, match='label_format'):
        _carrier(carriers['ups']).create_shipment(HERE, THERE, ONE, '03')


def test_fedex_rates_label_and_cancel(carriers, wire):
    sent, answers = wire
    answers['/rate/v1/rates/quotes'] = {'output': {'rateReplyDetails': [{
        'serviceType': 'FEDEX_GROUND',
        'ratedShipmentDetails': [{'rateType': 'LIST', 'totalNetCharge': 20},
                                 {'rateType': 'ACCOUNT', 'totalNetCharge': 15.81, 'shipmentRateDetail': {'currency': 'CAD'}}],
        'commit': {'transitDays': {'minimumTransitTime': 'TWO_DAYS', 'description': '2 Business Days'}}}]}}
    answers['/ship/v1/shipments'] = {'output': {'transactionShipments': [{
        'pieceResponses': [{'trackingNumber': '77', 'packageDocuments': [{'encodedLabel': 'aGk='}]}],
        'completedShipmentDetail': {'shipmentRating': {'shipmentRateDetails': [{'totalNetCharge': 15.81}]}}}]}}
    answers['/cancel'] = {'output': {'cancelledShipment': False}}
    fedex = _carrier(carriers['fedex'])
    rate, = fedex.rates(HERE, THERE, ONE)
    assert (rate.total_cost, rate.currency, rate.transit_days) == (15.81, 'CAD', 2)
    made = fedex.create_shipment(HERE, THERE, ONE, 'FEDEX_GROUND')
    asked = sent[-1][2]['requestedShipment']
    assert asked['shippingChargesPayment']['paymentType'] == 'SENDER' and asked['shipDatestamp']
    assert (made.tracking_number, made.total_cost) == ('77', 15.81)
    assert fedex.cancel_shipment('77') is False


def _usps(*rates):
    return {'pricingOptions': [{'shippingOptions': [{'rateOptions': [
        {'totalBasePrice': price, 'rates': [{'mailClass': code}],
         'commitment': {'name': f'{days} Days', 'expectedDeliveryDate': f'2027-01-0{days}'}}
        for code, price, days in rates]}]}]}


def test_usps_rates_are_the_sum_of_the_packages(carriers, wire):
    _sent, answers = wire
    ground, priority = 'USPS_GROUND_ADVANTAGE', 'PRIORITY_MAIL'
    answers['/shipments/v3/options/search'] = [
        _usps((ground, 9.17, 4), (ground, 12, 4), (priority, 14, 2)), _usps((ground, 5.03, 5))]
    rate, = _carrier(carriers['usps']).rates(HERE, THERE, ONE * 2)
    assert (rate.service_code, rate.total_cost, rate.transit_days, rate.delivery_date) == (ground, 14.2, 5, '2027-01-05')


def test_usps_and_customs_labels_are_refused_before_anything_is_sent(carriers, no_network):
    with pytest.raises(Refused, match='USPS labels'):
        _carrier(carriers['usps']).create_shipment(HERE, THERE, ONE, 'PRIORITY_MAIL')
    with pytest.raises(Refused, match='customs'):
        _carrier(carriers['dhl']).create_shipment(HERE, ABROAD, ONE, 'P')


def test_dhl_rates_and_tracking(carriers, wire):
    sent, answers = wire
    answers['/rates'] = {'products': [{'productCode': 'P', 'productName': 'EXPRESS WORLDWIDE', 'totalPrice': [
        {'currencyType': 'PULCL', 'price': 0}, {'currencyType': 'BILLC', 'priceCurrency': 'USD', 'price': 88.1}]}]}
    answers['/tracking'] = {'shipments': [{'status': 'Success', 'events': [
        {'date': '2027-01-07', 'time': '10:00:00', 'typeCode': 'OK', 'description': 'Delivered'},
        {'date': '2027-01-05', 'time': '09:00:00', 'typeCode': 'PU', 'description': 'Picked up'}]}]}
    dhl = _carrier(carriers['dhl'])
    rate, = dhl.rates(HERE, ABROAD, ONE * 2)
    assert rate.total_cost == 88.1
    asked = sent[-1][2]
    assert len(asked['packages']) == 2 and asked['isCustomsDeclarable'] is True
    assert asked['customerDetails']['receiverDetails']['cityName'] == 'Berlin'
    seen = dhl.track('1')
    assert (seen.status, seen.delivered) == ('Delivered', True)


@pytest.mark.parametrize('code, box, says', [('usps', {'weight_lbs': 5}, 'length'), ('ups', {}, 'weight')])
def test_what_a_price_needs_is_asked_for_not_assumed(carriers, no_network, code, box, says):
    with pytest.raises(Refused, match=says):
        _carrier(carriers[code]).rates(HERE, THERE, [base.Package(**box)])


@pytest.fixture
def labels_offered(monkeypatch):
    """As it will be when the shipping screens come."""
    monkeypatch.setattr(base, 'LABELS_OFFERED', True, raising=False)


# ── Only the carrier's own address, and nothing paid for by mistake ──

def _manage(client, action, conn, **params):
    return client.post('/wcapi/_manage/', {'action': action, 'params': {'connection_id': conn.pk, **params}},
                       content_type='application/json')


HOSTS = {'ups': 'wwwcie.ups.com', 'fedex': 'apis-sandbox.fedex.com', 'usps': 'apis-tem.usps.com', 'dhl': 'express.api.dhl.com'}


@pytest.mark.parametrize('code', HOSTS)
def test_the_server_calls_the_carriers_own_host_whatever_is_sent(client, django_user_model, carriers, monkeypatch, code):
    """No field of the Connection or of the request names the address; test mode unless told otherwise."""
    conn, went = carriers[code], []
    conn.config = {'carrier_code': code, 'endpoint': 'https://elsewhere.invalid', 'help_url': 'https://elsewhere.invalid'}
    conn.save()
    _give_keys(conn)                     # after: a change of address takes the keys off

    def answer(method, url, **kw):
        went.append((httpx.URL(url).host, kw['timeout'], kw.get('follow_redirects', False)))
        return httpx.Response(200, json={'access_token': 't'}, request=httpx.Request(method, url))
    answers_with(monkeypatch, answer)
    got = _rates(_login(client, django_user_model, is_superuser=True), conn, url='https://elsewhere.invalid')
    assert got.status_code == 200, got.content
    assert went and {host for host, _t, _r in went} == {HOSTS[code]}
    assert all(0 < t <= 30 and follows is False for _h, t, follows in went)


@pytest.mark.parametrize('code, action', [('ups', 'track_shipment'), ('fedex', 'track_shipment'), ('usps', 'track_shipment'),
                                          ('dhl', 'track_shipment'), ('ups', 'cancel_carrier_shipment'),
                                          ('fedex', 'cancel_carrier_shipment')])
@pytest.mark.parametrize('number', ['../../x', '1Z9?a=b', '1Z9/..', '1Z9%2F', '', 'é1'])
def test_a_tracking_number_is_letters_and_digits(client, django_user_model, carriers, wire, labels_offered, code, action, number):
    _give_keys(carriers[code])
    got = _manage(_login(client, django_user_model, is_superuser=True), action, carriers[code], tracking_number=number)
    assert got.status_code == 400 and got.json()['error']['code'] == 'tracking_number_invalid', got.content
    assert all(url.endswith('token') for _m, url, _j in wire[0])


def test_what_the_carrier_said_word_for_word_stays_on_the_server(client, django_user_model, carriers, wire):
    held = _give_keys(carriers['fedex'])
    wire[1]['/rate/v1/rates/quotes'] = {'output': {'rateReplyDetails': [{
        'serviceType': 'FEDEX_GROUND', 'payor': held['account_number'],
        'ratedShipmentDetails': [{'rateType': 'ACCOUNT', 'totalNetCharge': 9}]}]}}
    got = _rates(_login(client, django_user_model, is_superuser=True), carriers['fedex'])
    assert got.json()['data']['rates'][0]['total_cost'] == 9
    assert held['account_number'] not in got.content.decode() and 'raw' not in got.json()['data']['rates'][0]


def test_a_label_asks_for_what_it_needs(carriers, no_network):
    ups = _carrier(carriers['ups'])
    with pytest.raises(Refused, match='weight'):
        ups.ship(HERE, THERE, [base.Package()], '03')
    with pytest.raises(Refused, match='street'):
        ups.ship(HERE, base.Address(zip_code='27601'), ONE, '03')
    with pytest.raises(Refused, match='service'):
        ups.ship(HERE, THERE, ONE, '')
    with pytest.raises(Refused, match='one package at a time'):
        ups.ship(HERE, THERE, ONE * 2, '03')


def test_a_label_that_did_not_come_says_it_may_have_been_charged(carriers, wire, monkeypatch):
    _sent, answers = wire
    answers['/ship/v1/shipments'] = {'output': {'transactionShipments': []}}
    fedex = _carrier(carriers['fedex'])
    with pytest.raises(Refused, match='may have been charged'):
        fedex.ship(HERE, THERE, ONE, 'FEDEX_GROUND')

    def slow(*a, **k):
        raise httpx.ReadTimeout('slow')
    answers_with(monkeypatch, slow)
    with pytest.raises(Refused, match='may have been charged'):
        fedex.ship(HERE, THERE, ONE, 'FEDEX_GROUND')


def test_an_answer_with_no_token_is_said(carriers, wire):
    wire[1]['token'] = {}
    with pytest.raises(Refused, match='no token'):
        _carrier(carriers['ups']).rates(HERE, THERE, ONE)


# ── No label is bought or cancelled until there is a screen that keeps it ──

LABEL = {'origin': {'zip_code': '10001', 'city': 'New York', 'street1': '1 Main'},
         'destination': {'zip_code': '27601', 'city': 'Raleigh', 'street1': '2 Oak'}, 'packages': [BOX],
         'service_code': '03', 'tracking_number': '1Z9'}


@pytest.mark.parametrize('action', ['create_carrier_shipment', 'cancel_carrier_shipment'])
@pytest.mark.parametrize('role', ['superuser', 'admin', 'warehouse', 'sales', 'support'])
def test_no_one_buys_or_cancels_a_label_yet(client, django_user_model, carriers, no_network, role, action):
    who = _login(client, django_user_model, **({'is_superuser': True} if role == 'superuser' else {'role': role}))
    for code in CODES:
        _give_keys(carriers[code])
        got = _manage(who, action, carriers[code], **LABEL)
        assert got.status_code == 409 and got.json()['error']['code'] == 'labels_not_offered', (code, got.content)
        assert 'shipping screens' in got.json()['message']


UPS_LABEL = {'ShipmentResponse': {'ShipmentResults': {
    'PackageResults': [{'TrackingNumber': '1Z999', 'ShippingLabel': {'GraphicImage': 'aGk='}}],
    'ShipmentCharges': {'TotalCharges': {'MonetaryValue': '15.20'}}}}}


def _buys(client, django_user_model, carriers, monkeypatch, status, content, code='ups'):
    conn = carriers[code]
    _give_keys(conn)

    def answer(method, url, **kw):
        if url.endswith('token'):
            return httpx.Response(200, json={'access_token': 't'}, request=httpx.Request(method, url))
        return httpx.Response(status, content=content, request=httpx.Request(method, url))
    answers_with(monkeypatch, answer)
    return _manage(_login(client, django_user_model, is_superuser=True), 'create_carrier_shipment', conn, **LABEL)


@pytest.mark.parametrize('code', ['ups', 'fedex', 'dhl'])
@pytest.mark.parametrize('status, content', [(502, b'bad gateway'), (504, b''), (500, b'{}'), (408, b''), (200, b'<html>'), (200, b'[]'),
                                             (200, b'{"output": 5, "ShipmentResponse": 5, "documents": 5}')])
def test_a_label_answer_that_cannot_be_read_says_it_may_have_been_charged(
        client, django_user_model, carriers, monkeypatch, labels_offered, code, status, content):
    got = _buys(client, django_user_model, carriers, monkeypatch, status, content, code)
    assert got.status_code == 502 and 'may have been charged' in got.json()['message'], got.content


def test_a_label_the_carrier_turned_down_was_not_charged(client, django_user_model, carriers, monkeypatch, labels_offered):
    got = _buys(client, django_user_model, carriers, monkeypatch, 400, b'no such service')
    assert got.status_code == 502 and 'charged' not in got.json()['message'] and 'no such service' in got.json()['message']


@pytest.mark.parametrize('damage', ['a', '!!!!', ''])
def test_a_damaged_label_does_not_lose_the_tracking_number(client, django_user_model, carriers, monkeypatch, labels_offered, damage):
    answer = json.loads(json.dumps(UPS_LABEL))
    answer['ShipmentResponse']['ShipmentResults']['PackageResults'][0]['ShippingLabel']['GraphicImage'] = damage
    got = _buys(client, django_user_model, carriers, monkeypatch, 200, json.dumps(answer).encode())
    assert got.status_code == 502, got.content
    assert '1Z999' in got.json()['message'] and 'may have been charged' in got.json()['message']


@pytest.mark.parametrize('price', ['', 'NaN', None])
def test_an_empty_price_does_not_lose_the_label(client, django_user_model, carriers, monkeypatch, labels_offered, price):
    answer = json.loads(json.dumps(UPS_LABEL))
    answer['ShipmentResponse']['ShipmentResults']['ShipmentCharges']['TotalCharges']['MonetaryValue'] = price
    got = _buys(client, django_user_model, carriers, monkeypatch, 200, json.dumps(answer).encode())
    assert got.status_code == 200, got.content
    made = got.json()['data']
    assert (made['tracking_number'], made['label_data'], made['total_cost']) == ('1Z999', 'aGk=', None)


# ── What a carrier says back ──

@pytest.mark.parametrize('code', ['ups', 'fedex', 'usps', 'dhl'])
def test_a_key_across_the_cut_and_the_live_token_are_not_repeated(client, django_user_model, carriers, monkeypatch, code):
    held = _give_keys(carriers[code])
    first = held.get('client_secret') or held['password']
    live = secrets.token_hex(12)
    pair = base64.b64encode(f"{held.get('user_id') or held['client_id']}:{first}".encode()).decode()

    def answer(method, url, **kw):
        if url.endswith('token'):
            return httpx.Response(200, json={'access_token': live}, request=httpx.Request(method, url))
        return httpx.Response(400, text=f'Bearer {live} Basic {pair} '.ljust(290) + first, request=httpx.Request(method, url))
    answers_with(monkeypatch, answer)
    said = _rates(_login(client, django_user_model, is_superuser=True), carriers[code]).json()['message']
    assert 'answered 400' in said and '[key]' in said
    assert first[:6] not in said and pair[:12] not in said and (code == 'dhl' or live not in said)


def test_an_answer_too_large_is_not_read(carriers, monkeypatch):
    read = []

    class Endless(httpx.SyncByteStream):
        def __iter__(self):
            for _ in range(400):
                read.append(1)
                yield b' ' * 100_000
    answers_with(monkeypatch, lambda method, url, **kw: httpx.Response(200, stream=Endless(), request=httpx.Request(method, url)))
    with pytest.raises(Refused, match='too large'):
        _carrier(carriers['dhl']).track('1')
    assert len(read) < 150


# ── Django admin, when the owner has switched it on ──

class AdminOn:
    """The addresses as they are with ADMIN_ENABLED."""
    urlpatterns = [path('admin/', admin.site.urls)]


@pytest.fixture
def boss(rf, django_user_model, settings, carriers):
    settings.ROOT_URLCONF = AdminOn
    request = rf.get('/')
    request.user = django_user_model.objects.create_user(email='a@wc.test', password='x', username='', is_superuser=True, is_staff=True)
    return request


def test_django_admin_shows_whether_keys_are_set_and_never_one(boss, carriers):
    held = _give_keys(carriers['ups'])
    shown = {}
    for code in ('ups', 'fedex'):
        page = admin.site._registry[Connection].changeform_view(boss, str(carriers[code].pk))
        shown[code] = page.render().content.decode()
        assert 'name="encryption"' not in shown[code]
    assert not any(v in shown['ups'] for v in held.values())
    assert 'encryption: set' in shown['ups'] and 'encryption: not set' in shown['fedex']


def test_no_django_admin_form_holds_a_withheld_column(boss):
    """Contact is Django's own user page: its password line is read-only and shows no hash that could be used."""
    pages = {m: page for m, page in admin.site._registry.items() if secret_columns.withheld_columns(m) and m is not Contact}
    assert {Connection, Bundle} <= set(pages)
    for model, page in pages.items():
        withheld = secret_columns.withheld_columns(model)
        named = {n for _title, part in page.get_fieldsets(boss) for n in part['fields']}
        assert not withheld & (named | set(page.list_display) | set(page.get_search_fields(boss))), model
        assert not withheld & set(page.get_form(boss).base_fields), model


def test_no_django_admin_list_is_chosen_by_a_withheld_column(boss):
    for model, page in admin.site._registry.items():
        for lookup in ('encryption__credentials__password__startswith', 'connection__encryption__credentials__password__startswith'):
            assert not page.lookup_allowed(lookup, 'a', boss), (model, lookup)


# ── WC_HQ's token ──

@pytest.mark.parametrize('role', [r for r in access.ROLES if r not in access.CONNECTION_KEY_ROLES])
def test_only_an_owner_or_an_admin_keeps_the_wchq_token(shipped_access, db, role):
    upstream = Connection.objects.create(ida='wchq-conn-upstream', name='WC_HQ', type='api', status='active', security_level=1)
    _person, theirs = command_roles.login(role)
    assert command_roles.run(theirs, 'connection', upstream.pk, 'athena_token', {'token': 'ab12' * 16}).status_code in (403, 404)
    upstream.refresh_from_db()
    assert athena_token(upstream) == ''
