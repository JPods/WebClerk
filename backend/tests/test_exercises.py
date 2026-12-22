"""The flight simulator's exercises: demo data only, a fresh record each time, and it is kept (2026-12-20, Q435)."""
import copy
import importlib
from decimal import Decimal

import pytest
from django.apps import apps as django_apps
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.core.consoles import EXERCISES, exercise_settings
from apps.core.models import Contact, Setting
from apps.core.services import access, exercise
from apps.core.services.door import Refused

pytestmark = pytest.mark.django_db

@pytest.fixture
def world(demo_data, chart_of_accounts):
    """The customer and the item the shipped exercises name, with stock, and the exercises."""
    from apps.core.models.pending import Pending
    from apps.orgs.models import Customer
    from apps.products.models import Item, Warehouse
    from apps.products.services.inventory.inventory_layers import create_layer
    demo_data.refresh_from_db()         # the chart wrote on the profile too
    demo_data.config = {**demo_data.config, 'data_set': {'kind': 'demo'}}
    demo_data.save()
    customer = Customer.objects.create(ida='5527', company='Beacon', is_active=True, security_level=1)
    item = Item.objects.create(ida='AF-2809', name='Accelerometer', description='Triple-axis', is_active=True,
                               price={'base': '4.95', 'retail': '4.95'}, cost={'last': '2.97', 'avg': 2.97},
                               quantity={'on_hand': 0, 'allocated': 0, 'available': 0, 'on_in': 0}, security_level=1)
    warehouse = Warehouse.objects.create(code='WH1', name='Main')
    create_layer(item.pk, warehouse.pk, Decimal('50'), Decimal('2.97'), reason='test stock')
    Pending.objects.create(model_name='item', record_id=str(item.pk), purpose='inventory-opening',
                           changes={'on_hand': 50})
    call_command('seed_shipping_service', verbosity=0)
    call_command('seed_tax_jurisdictions', verbosity=0)
    call_command('seed_consoles', verbosity=0)
    # What the employee roles may do, as a company's data has it (core 0080; the shipped bundles).
    importlib.import_module('apps.core.migrations.0080_employee_roles_do_their_job').forward(django_apps, None)
    access.clear_cache()
    item.refresh_from_db()
    return customer, item


def _client(role='admin', n=1):
    person = Contact.objects.create(email=f'{role}{n}@example.com', role=role, is_staff=True, security_level=1)
    client = APIClient()
    client.force_authenticate(user=person)
    return client, person


def _command(client, ida, verb, status=200):
    pk = Setting.objects.get(purpose='wc:console', ida=ida).pk
    r = client.post(f'/wcapi/setting/{pk}/{verb}/', {}, format='json')
    assert r.status_code == status, r.content
    return r.json()['data']['result'] if status == 200 else r.json()


def _read(client, record):
    r = client.get(f'/wcapi/{record["model"]}/{record["id"]}/')
    assert r.status_code == 200, r.content
    return r.json()['data']['record']


def _put(client, record, body):
    r = client.put(f'/wcapi/{record["model"]}/{record["id"]}/', body, format='json')
    assert r.status_code == 200, r.content


# ── create an invoice, capture time ───────────────────────────────────

@pytest.mark.parametrize('role', ['admin', 'sales', 'warehouse'])
def test_an_invoice_is_made_changed_and_kept(world, role):
    from apps.accounts.models import GlJournal
    from apps.transactions.models import Invoice
    client, person = _client(role)
    prefs = copy.deepcopy(person.prefs)
    started = _command(client, 'create-invoice', 'start')
    made = started['made']
    invoice = _read(client, made)
    line = invoice['lines'][0]
    assert invoice['status'] not in ('released', 'paid') and not invoice.get('dt_journaled')
    assert float(line['quantity']['active']) == 1 and float(line['price']['unit']) == 4.95
    assert float(line['cost']['unit']) == 2.97 and line['item']['description'] == 'Triple-axis'
    held = _read(client, started['named']['item'])['quantity']['on_hand']
    owed = _read(client, started['named']['customer'])['financial']['customer']['balances']['due']

    _put(client, made, {'lines': [{'id': line['id'], 'quantity': {'active': 3}, '_dirty': True}]})
    assert _read(client, made)['totals']['total'] > invoice['totals']['total']
    assert _read(client, started['named']['item'])['quantity']['on_hand'] == held - 2
    assert _read(client, started['named']['customer'])['financial']['customer']['balances']['due'] > owed
    preview = client.post(f'/wcapi/invoice/{made["id"]}/journal_preview/', {}, format='json').json()['data']['result']
    assert preview['balanced'] and not preview['posted'] and preview['entries']

    kept = Invoice.objects.get()
    assert kept.pk == made['id'] and not kept.dt_journaled and not GlJournal.objects.exists()
    person.refresh_from_db()
    assert person.prefs == prefs, 'nothing is noted on the person'


@pytest.mark.parametrize('role', ['admin', 'sales', 'warehouse'])
def test_time_goes_on_a_fresh_action_every_time_even_for_the_same_hour(world, role):
    from apps.core.models import Action
    client, _ = _client(role)
    out = 1797000000000
    for run in (1, 2):
        made = _command(client, 'capture-time', 'start')['made']
        r = client.post(f'/wcapi/action/{made["id"]}/clock_change/',
                        {'dt_in': out - 3600000, 'dt_out': out, 'percent_active': 100, 'reason': ''}, format='json')
        assert r.status_code == 200, r.content
        from apps.transactions.models import TimeEntry
        piece = TimeEntry.objects.get(action_id=made['id'], source='clock')
        assert (piece.dt_end - piece.dt_begin, piece.hours) == (3600000, 1)
        assert Action.objects.count() == run


def test_many_runs_each_make_their_own_invoice_until_the_stock_is_too_low(world):
    """50 on hand, 3 sold by a run: 16 runs. The next is refused by name, and makes nothing."""
    from apps.core.models import Pending
    from apps.transactions.models import Invoice
    _, item = world
    client, _ = _client()
    seen = set()
    for _ in range(16):
        made = _command(client, 'create-invoice', 'start')['made']
        line = _read(client, made)['lines'][0]
        assert float(line['quantity']['active']) == 1 and float(line['price']['unit']) == 4.95
        _put(client, made, {'lines': [{'id': line['id'], 'quantity': {'active': 3}, '_dirty': True}]})
        seen.add((made['id'], made['ida']))
    item.refresh_from_db()
    assert len(seen) == len({ida for _, ida in seen}) == 16 and float(item.quantity['on_hand']) == 2
    said = _command(client, 'create-invoice', 'start', status=409)
    assert said['error']['code'] == 'exercise_stock'
    assert 'sells 3 of item AF-2809, and 2 are on hand' in said['message']
    assert Invoice.objects.count() == 16 and not Pending.objects.filter(purpose='inventory-deficit').exists()


# ── who may start, and where ──────────────────────────────────────────

@pytest.mark.parametrize('server, database', [('live', 'demo'), ('demo', 'live'), ('training', 'training')])
def test_the_server_refuses_outside_demo_data(world, demo_data, settings, server, database):
    from apps.transactions.models import Invoice
    client, _ = _client()
    settings.DATA_SET_KIND = server
    demo_data.refresh_from_db()
    demo_data.config = {**demo_data.config, 'data_set': {'kind': database}}
    demo_data.save()
    assert _command(client, 'create-invoice', 'start', status=403)['error']['code'] == 'demo_only'
    assert not Invoice.objects.exists()


@pytest.mark.parametrize('ida, model', [('create-invoice', 'invoice'), ('capture-time', 'action')])
def test_a_role_that_may_not_create_is_told_so_and_nothing_is_made(world, ida, model):
    from apps.core.models import Action
    from apps.transactions.models import Invoice
    definition = Setting.objects.get(purpose='wc:model', parent_model=model)
    definition.config['access']['roles']['sales']['create'] = False
    definition.save()
    access.clear_cache()
    client, _ = _client(role='sales')
    said = _command(client, ida, 'start', status=403)
    assert said['error']['code'] == 'exercise_needs_create'
    assert 'your role may not create them' in said['message'] and model in said['message']
    assert not Invoice.objects.exists() and not Action.objects.exists()


def test_a_missing_record_is_named_and_nothing_is_made(world):
    from apps.transactions.models import Invoice
    customer, item = world
    item.is_active = False
    item.save()
    client, _ = _client()
    said = _command(client, 'create-invoice', 'start', status=409)
    assert 'item AF-2809' in said['message'] and not Invoice.objects.exists()


def test_a_customer_login_and_a_simulation_are_refused(world):
    customer, _ = world
    portal = Contact.objects.create(email='c@example.com', role='customer', customer_id=customer.pk)
    client = APIClient()
    client.force_authenticate(user=portal)
    assert _command(client, 'create-invoice', 'start', status=403)['error']['code'] == 'command_not_permitted'
    admin, _ = _client()
    assert _command(admin, 'first-sale', 'start', status=400)['error']['code'] == 'not_an_exercise'


# ── the script's shape ────────────────────────────────────────────────

def _with(change):
    config = copy.deepcopy(exercise_settings()[0]['config'])
    change(config)
    return config


@pytest.mark.parametrize('change, says', [
    (lambda c: c['steps'][1].update(point='status', enter='released'), 'never posts'),
    (lambda c: c['steps'][1].update(point='dt_journaled', enter=1), 'never posts'),
    (lambda c: c['start']['values'].update(status='released'), 'never posts'),
    (lambda c: c['start']['values'].update(_approve=True), 'never posts'),
    (lambda c: c['steps'][0].update(button='journalize'), 'may press'),
    (lambda c: c['steps'][1].update(then=[{'button': 'release'}]), 'may press'),
    (lambda c: c['steps'][1].pop('enter'), 'enters nothing'),
    (lambda c: c['steps'][1].update(button='span-add'), 'one point'),
    (lambda c: c['steps'][1].update(sends='x'), 'nothing reads'),
    (lambda c: c['steps'][1]['expect'][0].update(of='vendor'), 'of which record'),
    (lambda c: c['steps'][1]['expect'][0].update(change='more'), 'a change is'),
    (lambda c: c['start'].update(model='setting'), 'not a record'),
    (lambda c: c.update(steps=[]), 'no steps'),
])
def test_a_script_that_posts_sends_or_cannot_run_is_refused(change, says):
    with pytest.raises(Refused, match=says):
        exercise.check_script(_with(change))


def test_the_shape_is_checked_on_save(world):
    client, _ = _client()
    setting = Setting.objects.get(purpose='wc:console', ida='create-invoice')
    bad = _with(lambda c: c['steps'][1].update(point='status', enter='released'))
    r = client.put(f'/wcapi/setting/{setting.pk}/', {'config': bad}, format='json')
    assert r.status_code >= 400, r.content
    setting.refresh_from_db()
    assert setting.config['steps'][1]['point'] == 'lines[0].quantity.active'


def test_every_shipped_exercise_is_sound():
    assert [s['ida'] for s in exercise_settings()] == [e['id'] for e in EXERCISES] == ['create-invoice', 'capture-time']
