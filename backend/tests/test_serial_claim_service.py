"""A serial's claim and service are Actions; serial~resolve states the outcome (Bill, 2026-11-29)."""
from datetime import datetime, timedelta, timezone

import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.models.action import Action
from apps.core.models.log import Log

pytestmark = pytest.mark.django_db


def _ms(when):
    return int(when.timestamp() * 1000)


@pytest.fixture(autouse=True)
def operations_work_serials():
    """As the shipped definition and wc_demo have it: the operations roles edit serials. Action
    rights are not granted: the serial verbs open and complete their Actions themselves."""
    from tests.test_order_commands import _grant
    _grant('serial', 'warehouse', {'view': ['@all'], 'edit': ['@all'], 'scope': {}, 'create': True})


@pytest.fixture
def unit():
    from apps.orgs.models import Customer
    from apps.products.models import Item, Serial
    from apps.transactions.models import Invoice
    customer = Customer.objects.create(company='Claim Co')
    item = Item.objects.create(name='Pump', ida='PUMP-1')
    invoice = Invoice.objects.create(customer_id=customer.pk, security_level=1)
    serial = Serial.objects.create(item_id=item.pk, item_ida=item.ida, serial_ida='SN-100', status='issued',
                                   security_level=1,
                                   warranty={'days': 365, 'dt_end': _ms(datetime.now(timezone.utc) + timedelta(days=30))})
    serial.set_sale_links(customer=customer.pk, invoice=invoice.pk)
    serial.save()
    return serial, customer, invoice


def _client(role='warehouse'):
    import uuid
    user = Contact.objects.create(email=f'{role}-{uuid.uuid4().hex[:8]}@example.com', role=role)
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _run(client, serial, verb, **body):
    response = client.post(f'/wcapi/serial/{serial.pk}/{verb}/', body, format='json')
    if response.status_code >= 500 or (response.status_code == 404 and b'not_found' in response.content):
        raise AssertionError(f'{verb}: {response.status_code} {response.content[:400]!r}')
    return response


def _linked(action, bucket):
    return [l['id'] for l in ((action.refs or {}).get('links') or {}).get(bucket) or []]


def test_a_claim_is_an_action_linking_serial_customer_and_invoice(unit):
    serial, customer, invoice = unit
    response = _run(_client(), serial, 'claim', notes='leaks')
    assert response.status_code == 200, response.content
    result = response.json()['data']['result']
    claim = Action.objects.get(pk=result['claim_id'])
    assert claim.purpose == 'warranty-claim' and claim.status == 'open'
    assert _linked(claim, 'serial') == [serial.pk] and _linked(claim, 'customer') == [customer.pk]
    assert _linked(claim, 'invoice') == [invoice.pk]
    assert claim.config['serial']['in_warranty'] is True and claim.config['serial']['chargeable'] is False
    serial.refresh_from_db()
    assert serial.status == 'warranty' and _linked(serial, 'action') == [claim.pk]
    assert serial.config['actions'][-1]['action'] == 'Warranty claim opened'
    assert Log.objects.filter(purpose='audit', model_name__iexact='action', record_id=claim.pk).exists()


def test_out_of_warranty_the_claim_still_opens_chargeable(unit):
    serial = unit[0]
    serial.warranty = {'days': 1, 'dt_end': _ms(datetime.now(timezone.utc) - timedelta(days=1))}
    serial.save()
    response = _run(_client(), serial, 'claim')
    assert response.status_code == 200, response.content
    result = response.json()['data']['result']
    assert result['chargeable'] is True and Action.objects.get(pk=result['claim_id']).config['serial']['chargeable']


def test_a_unit_in_stock_has_no_claim(unit):
    serial = unit[0]
    serial.status = 'available'
    serial.save()
    response = _run(_client(), serial, 'claim')
    assert response.status_code == 409 and 'not_with_a_customer' in str(response.content)


def test_one_action_carries_the_units_problem(unit):
    """Bill, 2026-12-01: "should be only one at this time"."""
    serial = unit[0]
    client = _client()
    claim_id = _run(client, serial, 'claim').json()['data']['result']['claim_id']
    first = _run(client, serial, 'service', notes='replace seal').json()['data']['result']
    second = _run(client, serial, 'service', notes='test run').json()['data']['result']
    assert first['action_id'] == second['action_id'] == claim_id and first['opened'] is False
    action = Action.objects.get(pk=claim_id)
    assert action.config['serial']['service']['notes'] == 'test run'
    assert [c['mgs'] for c in action.comments['process'] if c.get('source') == 'serial~service'] == [
        'Unit in service. replace seal', 'Unit in service. test run']
    serial.refresh_from_db()
    assert serial.status == 'in-service' and _linked(serial, 'action') == [claim_id]
    again = _run(client, serial, 'claim')
    assert again.status_code == 409 and 'action_open' in str(again.content)


def test_service_with_no_claim_opens_the_one_action(unit):
    serial = unit[0]
    result = _run(_client(), serial, 'service', notes='out of warranty repair').json()['data']['result']
    action = Action.objects.get(pk=result['action_id'])
    assert result['opened'] is True and action.purpose == 'serial-service' and _linked(action, 'serial') == [serial.pk]


def test_the_action_is_assigned_to_the_employee_and_the_customers_contact_and_links_the_units_contact(unit):
    serial, customer, _ = unit
    placed_with = Contact.objects.create(email='enduser@example.com', attention='End User')
    at_customer = Contact.objects.create(email='buyer@example.com', attention='Buyer', customer_id=customer.pk)
    refs = dict(serial.refs)
    refs['links'] = {**refs['links'], 'contact': [{'id': placed_with.pk, 'attention': 'End User'}]}
    type(serial).objects.filter(pk=serial.pk).update(refs=refs)
    client = _client()
    result = _run(client, serial, 'claim', customer_contact_id=at_customer.pk).json()['data']['result']
    action = Action.objects.get(pk=result['claim_id'])
    # The unit's contact, and each person the action is assigned to (Bill, 2026-12-11).
    assert _linked(action, 'contact')[0] == placed_with.pk
    assert set(_linked(action, 'contact')) == {placed_with.pk} | {p['id'] for p in action.assigned_to}
    assert [p['id'] for p in action.assigned_to][1] == at_customer.pk and len(action.assigned_to) == 2
    assert action.assigned_to[0]['email'].startswith('warehouse-')


@pytest.mark.parametrize('outcome,status', [('to-customer', 'issued'), ('to-stock', 'available'), ('scrapped', 'scrapped')])
def test_resolve_states_the_outcome_and_completes_the_actions(unit, outcome, status):
    serial = unit[0]
    client = _client()
    claim_id = _run(client, serial, 'claim').json()['data']['result']['claim_id']
    assert _run(client, serial, 'service').json()['data']['result']['action_id'] == claim_id
    result = _run(client, serial, 'resolve', outcome=outcome).json()['data']['result']
    serial.refresh_from_db()
    assert serial.status == status and result['actions_completed'] == [claim_id]
    for pk in (claim_id,):
        a = Action.objects.get(pk=pk)
        assert a.status == 'complete' and a.config['serial']['outcome'] == outcome
    if outcome == 'to-stock':
        assert not _linked(serial, 'customer')


def test_resolve_needs_an_outcome(unit):
    response = _run(_client(), unit[0], 'resolve')
    assert response.status_code == 400 and 'to-customer' in str(response.content), response.content


def test_a_portal_customer_does_not_run_them(unit):
    serial, customer, _invoice = unit
    user = Contact.objects.create(email='portal-claim@example.com', role='customer', customer_id=customer.pk)
    client = APIClient()
    client.force_authenticate(user=user)
    assert _run(client, serial, 'claim').status_code in (403, 404)


def test_every_new_status_is_on_the_shipped_list():
    import json
    from pathlib import Path
    from apps.products.models.serial import SERIAL_STATUS_CHOICES
    backend = Path(__file__).resolve().parents[1]
    for name in ('init-bundle.json', 'settings-bundle.json', 'demo-bundle.json'):
        bundle = json.loads((backend / name).read_text())
        [d] = [s for s in bundle['settings'] if s.get('purpose') == 'wc:model' and s.get('parent_model') == 'serial']
        listed = {o['value'] for o in d['config']['selectlists']['status']}
        assert {v for v, _l in SERIAL_STATUS_CHOICES} <= listed, (name, listed)
        assert not listed & {'sold', 'in-repair'}, name                 # one word per state
        options = {o['value'] for o in (d['config'].get('behaviors', {}).get('status') or {}).get('options', [])}
        assert not options or options == listed, name                  # the behaviour's copy agrees



@pytest.mark.parametrize('verb,body', [('claim', {}), ('service', {}), ('resolve', {'outcome': 'to-stock'})])
def test_each_verb_fires_its_hooks_and_writes_the_serials_change_report(unit, verb, body):
    from unittest import mock
    from apps.core.services.behaviours import behaviour_for
    serial = unit[0]
    if verb == 'resolve':
        _run(_client(), serial, 'claim')
    cls = type(behaviour_for('serial'))
    with mock.patch.object(cls, f'before_{verb}', create=True) as before, \
         mock.patch.object(cls, f'after_{verb}', create=True) as after:
        response = _run(_client(), serial, verb, **body)
    assert response.status_code == 200, response.content
    assert before.call_count == 1 and after.call_count == 1 and before.call_args.args[0].verb == verb
    assert Log.objects.filter(purpose='audit', model_name__iexact='serial', record_id=serial.pk).exists()


def test_a_unit_in_stock_is_issued_then_claimed_as_bill_will_from_the_screen(unit):
    serial, customer, invoice = unit
    serial.status, serial.warranty = 'available', {}
    serial.save()
    client = _client()
    issued = _run(client, serial, 'issue', customer_id=customer.pk, invoice_id=invoice.pk, warranty_months=12)
    assert issued.status_code == 200, issued.content
    serial.refresh_from_db()
    assert serial.status == 'issued' and serial.warranty.get('dt_end')
    result = _run(client, serial, 'claim').json()['data']['result']
    assert result['in_warranty'] is True and result['chargeable'] is False


def test_a_claims_facts_are_declared_and_no_save_writes_them(unit):
    """config.serial was not in the Action schema: any later save of the Action's config was refused,
    and a dataset holding a serviced unit could not be loaded (JPods sample database, 2026-12-26)."""
    from apps.core.services.save_envelope import validate_envelope
    serial, *_ = unit
    client = _client()
    for verb, body in (('claim', {'notes': 'leaks'}), ('service', {'notes': 'seal'}), ('resolve', {'outcome': 'to-customer'})):
        response = _run(client, serial, verb, **body)
        assert response.status_code == 200, response.content
        serial.refresh_from_db()
    action = Action.objects.get(purpose='warranty-claim')
    facts = action.config['serial']
    assert facts['in_warranty'] is True and facts['service']['notes'] == 'seal' and facts['outcome'] == 'to-customer'
    assert validate_envelope(action, 'action') == []
    response = _client('admin').patch(f'/wcapi/action/{action.pk}/', {
        'config': {**action.config, 'serial': {**facts, 'chargeable': True}}, 'version': action.version}, format='json')
    assert response.status_code == 200, response.content
    action.refresh_from_db()
    assert action.config['serial'] == facts


def _config_is_valid(action):
    from apps.core.services.save_envelope import validate_envelope
    return validate_envelope(action, 'action') == []


@pytest.mark.parametrize('verb, body', [('service', {}), ('claim', {}), ('resolve', {'outcome': 'to-customer'})])
def test_notes_that_are_no_text_are_refused_and_nothing_is_written(unit, verb, body):
    """Review of fix/w21, F2: they were stored as sent, and every later save of the config was refused."""
    serial, *_ = unit
    client = _client()
    if verb != 'claim':
        assert _run(client, serial, 'claim').status_code == 200
    before = (type(serial).objects.get(pk=serial.pk).status, [(a.pk, a.status, a.config) for a in Action.objects.order_by('pk')])
    response = _run(client, serial, verb, **body, notes=['leaks'])
    assert response.status_code == 400 and 'notes' in response.json()['message'], response.content
    assert before == (type(serial).objects.get(pk=serial.pk).status,
                      [(a.pk, a.status, a.config) for a in Action.objects.order_by('pk')])


@pytest.mark.parametrize('claimed', [False, True])
def test_empty_notes_are_no_notes(unit, claimed):
    serial, *_ = unit
    client = _client()
    if claimed:
        assert _run(client, serial, 'claim', notes=None).status_code == 200
    assert _run(client, serial, 'service', notes=None).status_code == 200
    [action] = Action.objects.filter(purpose__in=('warranty-claim', 'serial-service'))
    assert action.config['serial']['service']['notes'] == '' and _config_is_valid(action)


@pytest.mark.parametrize('days, covered', [(30, True), (-30, False)])
def test_a_warranty_end_is_epoch_ms_on_the_unit_and_in_the_claims_facts(unit, days, covered):
    """Bill, 2026-12-26: "They should be stored UCT dt_". The reader took text only, so a unit stored
    as the rule says read as out of warranty."""
    serial, *_ = unit
    end = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=days)
    type(serial).objects.filter(pk=serial.pk).update(warranty={'days': 365, 'dt_end': int(end.timestamp() * 1000)})
    assert _run(_client(), serial, 'claim').status_code == 200
    action = Action.objects.get(purpose='warranty-claim')
    facts = action.config['serial']
    assert facts['in_warranty'] is covered and facts['chargeable'] is not covered
    assert facts['dt_warranty_end'] == _ms(end) and _config_is_valid(action)


def test_facts_the_schema_does_not_declare_are_not_recorded():
    from apps.core.services.door import Refused
    from apps.products.services.serial.serial_service import _record_facts
    action = Action.objects.create(action={'en': 'Claim'})
    for facts in ({'outcome': 'banana'}, {'in_warranty': 'yes'}, {'serial_id': '7'}, {'dt_warranty_end': '2027-01-01'}, {'color': 'red'},
                  {'opened_by': {'id': '7'}}, {'service': {'notes': None}}):
        with pytest.raises(Refused) as refused:
            _record_facts(action, facts)
        assert refused.value.status == 400 and next(iter(facts)) in refused.value.message
    action.refresh_from_db()
    assert 'serial' not in (action.config or {})


def test_every_date_a_sold_and_serviced_unit_holds_is_epoch_ms():
    from apps.orgs.models import Customer
    from apps.products.models import Item, Serial
    from apps.products.services.serial import serial_ops
    customer, item = Customer.objects.create(company='Epoch Co'), Item.objects.create(name='Pump', ida='PUMP-9')
    serial = Serial.objects.create(item_id=item.pk, item_ida=item.ida, serial_ida='SN-900', security_level=1)
    serial.receive(warranty_days=365)
    serial.issue_on_invoice(customer.pk, None)
    dates = [serial.config['dt_received'], serial.config['dt_shipped'], serial.warranty['dt_start'], serial.warranty['dt_end'],
             serial.warranty['shelf_life']['dt_start'], serial.warranty['shelf_life']['dt_end']]
    assert all(type(ms) is int for ms in dates) and serial.config['days_on_plan'] == 0
    assert [s.pk for s in serial_ops.warranty_due(days_ahead=500)] == [serial.pk]      # compared numbers to text: none found
    assert serial_ops.warranty_due(days_ahead=30) == [] and serial_ops.warranty_expired() == []


def test_the_migration_turns_stored_text_into_epoch_ms(unit):
    import importlib
    from django.apps import apps
    migrate = importlib.import_module('apps.products.migrations.0034_serial_dates_are_epoch_ms').to_epoch_ms
    serial, *_ = unit
    text, ms = '2027-12-28T15:00:20.062907+00:00', 1830006020062
    Serial = type(serial)
    Serial.objects.filter(pk=serial.pk).update(
        config={'dt_received': text, 'dt_shipped': None},
        warranty={'days': 365, 'dt_start': ms, 'dt_end': text, 'shelf_life': {'days': 90, 'dt_start': text[:19], 'dt_end': text}})
    action = Action.objects.create(action={'en': 'Claim'})
    Action.objects.filter(pk=action.pk).update(config={'serial': {'warranty_end': text, 'service': {'dt': '2027-12-28T15:00:20Z', 'notes': ''}}})
    for _ in range(2):                                # a second run changes nothing
        migrate(apps, None)
        serial.refresh_from_db()
        action.refresh_from_db()
        assert serial.config == {'dt_received': ms, 'dt_shipped': None}
        assert serial.warranty == {'days': 365, 'dt_start': ms, 'dt_end': ms,
                                   'shelf_life': {'days': 90, 'dt_start': 1830006020000, 'dt_end': ms}}
        assert action.config['serial'] == {'dt_warranty_end': ms, 'service': {'dt': 1830006020000, 'notes': ''}}
        assert _config_is_valid(action)
    Serial.objects.filter(pk=serial.pk).update(warranty={'dt_end': 'next spring'})
    with pytest.raises(ValueError, match=f'Serial {serial.pk} warranty.dt_end'):
        migrate(apps, None)


@pytest.mark.parametrize('bad', ['2027-01-01', '2027-01-01T00:00:00Z', 1830006020, 1830006020000.5, True])
@pytest.mark.parametrize('at', ['warranty', 'shelf_life', 'config', 'warranty path', 'shelf_life path', 'config path'])
def test_a_date_that_is_not_epoch_ms_is_refused_at_the_door_with_what_to_send(unit, at, bad):
    from apps.core.services.door import Actor, Refused
    from apps.core.services.save import save_record
    serial, *_ = unit
    before = dict(serial.warranty)
    sent = {'warranty': {'warranty': {'dt_end': bad}}, 'shelf_life': {'warranty': {'shelf_life': {'days': 90, 'dt_end': bad}}},
            'config': {'config': {'dt_received': bad}}, 'warranty path': {'warranty.dt_end': bad},
            'shelf_life path': {'warranty.shelf_life.dt_end': bad}, 'config path': {'config.dt_received': bad}}[at]
    boss = Actor(user=Contact.objects.create(email='boss@example.com', role='admin', is_superuser=True))
    with pytest.raises(Refused) as refused:
        save_record(boss, {'model_name': 'serial', 'id': serial.pk, **sent})
    assert refused.value.status == 400 and 'epoch milliseconds' in str(refused.value.message)
    serial.refresh_from_db()
    assert serial.warranty == before


def test_a_file_with_a_warranty_date_in_text_is_refused():
    from apps.core.services.row_refusals import RowsRefused, refuse_undeclared
    row = {'id': 9, 'serial_ida': 'SN-9', 'warranty': {'days': 365, 'dt_end': '2027-01-01'}}
    with pytest.raises(RowsRefused) as refused:
        refuse_undeclared({'products.Serial': [row]})
    assert 'warranty.dt_end' in str(refused.value) and 'products.Serial 9' in str(refused.value)
    refuse_undeclared({'products.Serial': [{**row, 'warranty': {'days': 365, 'dt_end': 1830006020000}}]})


def test_a_stored_text_date_is_refused_by_name_never_a_crash_nor_a_charge(unit):
    from apps.products.services.serial.serial_trends import consolidate_serial_trends
    serial, *_ = unit
    type(serial).objects.filter(pk=serial.pk).update(warranty={'days': 365, 'dt_end': '2027-01-01'})
    response = _run(_client(), serial, 'claim')
    assert response.status_code == 409 and 'warranty.dt_end' in response.json()['message']
    assert not Action.objects.filter(purpose='warranty-claim').exists()
    assert consolidate_serial_trends(serial.item_id).config['data']['warranty']['unreadable'] == 1


def _migrate():
    import importlib
    from django.apps import apps
    importlib.import_module('apps.products.migrations.0034_serial_dates_are_epoch_ms').to_epoch_ms(apps, None)


@pytest.mark.parametrize('zone, ends', [('America/Chicago', 1830059940000), (None, 1830038340000), ('Maple Ford', None)])
def test_the_migration_reads_a_day_as_its_last_minute_where_the_company_is(unit, zone, ends):
    from apps.core.models import Setting
    serial, *_ = unit
    company = Setting.objects.filter(purpose='wc:company_profile', is_active=True).first()
    if company is None:
        company = Setting(purpose='wc:company_profile', name='Company')
        company._setting_create_authorized = True
        company.save()
    Setting.objects.filter(pk=company.pk).update(config={**(company.config or {}), 'regional': {'timezone': zone} if zone else {}})
    type(serial).objects.filter(pk=serial.pk).update(warranty={'dt_end': '2027-12-28'})
    if ends is None:                       # a zone that is none: named, not guessed
        with pytest.raises(ValueError, match='regional.timezone'):
            _migrate()
        return
    _migrate()
    serial.refresh_from_db()
    assert serial.warranty['dt_end'] == ends


def test_the_migration_stops_on_seconds_and_passes_an_empty_claim(unit):
    serial, *_ = unit
    action = Action.objects.create(action={'en': 'Claim'})
    Action.objects.filter(pk=action.pk).update(config={'serial': None})
    _migrate()
    action.refresh_from_db()
    assert action.config == {'serial': None}
    Action.objects.filter(pk=action.pk).update(config={'serial': 'SN-1'})
    with pytest.raises(ValueError, match=f'Action {action.pk} config.serial'):
        _migrate()
    Action.objects.filter(pk=action.pk).delete()
    for bad in (1830006020, 1830006020000.5, '1830006020000', '12/28/2027', '1970-01-02', True, ['2027-12-28']):
        type(serial).objects.filter(pk=serial.pk).update(warranty={'dt_end': bad})
        with pytest.raises(ValueError, match=f'Serial {serial.pk} warranty.dt_end'):
            _migrate()
    for value, kept in ((0, 0), (None, None), ('', None), ('  ', None), (1830006020000.0, 1830006020000),
                        ('2027-12-28T09:00:20-06:00', 1830006020000)):
        type(serial).objects.filter(pk=serial.pk).update(warranty={'dt_end': value})
        _migrate()
        serial.refresh_from_db()
        assert serial.warranty == {'dt_end': kept} and type(serial.warranty['dt_end']) is type(kept)
