"""Carriers on Connections: each company's own keys, kept where no read shows them, used by the
server, and a refusal that says what to do when they are missing (Bill, 2026-12-26, Q612).
No test reaches a carrier: httpx.request is replaced."""
import secrets

import httpx
import pytest
from django.core.management import call_command

from apps.sync.models import Connection
from apps.sync.services.connections import credentials
from apps.transactions.services.fulfillment.carriers import base
from tests.utils import sign_in

pytestmark = pytest.mark.django_db
BOX = {'weight_lbs': 5, 'length_in': 10, 'width_in': 8, 'height_in': 4}
CODES = ('ups', 'fedex', 'usps', 'dhl', 'local')


@pytest.fixture
def carriers(db):
    idas = [f'conn-carrier-{c}' for c in CODES]
    call_command('seed_connections', only=','.join(idas), verbosity=0)
    return {c: Connection.objects.get(ida=f'conn-carrier-{c}') for c in CODES}


@pytest.fixture
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError('a test reached for the network')
    monkeypatch.setattr(httpx, 'request', refuse)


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


def test_a_reseed_keeps_the_keys_and_the_status(carriers):
    kept = _give_keys(carriers['ups'])
    call_command('seed_connections', only='conn-carrier-ups', force=True, verbosity=0)
    conn = Connection.objects.get(ida='conn-carrier-ups')
    assert conn.status == 'active' and credentials(conn)['client_secret'] == kept['client_secret']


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


@pytest.mark.parametrize('role', ['customer', 'vendor', 'sales', 'warehouse'])
def test_only_who_may_edit_connections_enters_keys(client, django_user_model, carriers, role):
    answer = _post(_login(client, django_user_model, role), carriers['ups'], 'keep_keys', {'keys': {'client_id': 'x'}})
    assert answer.status_code in (403, 404)
    carriers['ups'].refresh_from_db()
    assert credentials(carriers['ups'])['client_id'] == ''


def test_a_key_the_carrier_does_not_take_is_refused_unrepeated(client, django_user_model, carriers):
    boss = _login(client, django_user_model, is_superuser=True)
    answer = _post(boss, carriers['ups'], 'keep_keys', {'keys': {'pasted-by-mistake': 'v'}})
    assert answer.status_code == 400 and 'pasted-by-mistake' not in answer.json()['message']
    other = Connection.objects.create(name='Partner', type='api', status='active')
    assert _post(boss, other, 'keep_keys', {'keys': {}}).status_code == 409


@pytest.mark.parametrize('code', ['ups', 'fedex', 'usps', 'dhl'])
def test_no_keys_is_a_refusal_that_says_what_to_do(client, django_user_model, carriers, no_network, code):
    conn = carriers[code]
    Connection.objects.filter(pk=conn.pk).update(status='active')
    answer = _rates(_login(client, django_user_model, is_superuser=True), conn)
    assert answer.status_code == 409
    assert conn.name in answer.json()['message'] and 'Carrier keys' in answer.json()['message']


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
    monkeypatch.setattr(httpx, 'request', answer)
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
    monkeypatch.setattr(httpx, 'request', answer)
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
    from apps.core.services.door import Refused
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
    from apps.core.services.door import Refused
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
    from apps.core.services.door import Refused
    with pytest.raises(Refused, match=says):
        _carrier(carriers[code]).rates(HERE, THERE, [base.Package(**box)])
