"""The flight simulator's exercises: demo data only, made by start, gone at finish (2026-12-20)."""
import copy
import json
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.db import connection
from rest_framework.test import APIClient

from apps.core.consoles import EXERCISES, exercise_settings
from apps.core.models import Contact, Setting
from apps.core.services import exercise
from apps.core.services.door import Refused

pytestmark = pytest.mark.django_db

#: Written on a record whenever it is saved or recomputed, and not a figure: they do move on.
BOOKKEEPING = {'version', 'dt_modified', 'dt_computed', 'metadata'}
#: History that stays: it says what happened, and the stock rows cancel.
HISTORY = {'pending', 'products_inventorymovement', 'logs'}


def _rows():
    """Every row of every table."""
    out = {}
    with connection.cursor() as c:
        c.execute("select table_name from information_schema.tables "
                  "where table_schema='public' and table_type='BASE TABLE'")
        for (table,) in c.fetchall():
            c.execute(f'select to_jsonb(x) from "{table}" x')
            rows = [r[0] if isinstance(r[0], dict) else json.loads(r[0]) for r in c.fetchall()]
            out[table] = {str(r.get('id', json.dumps(r, sort_keys=True))): r for r in rows}
    return out


def _moved(before, after, path=''):
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(set(before) | set(after)):
            if key not in BOOKKEEPING:
                yield from _moved(before.get(key), after.get(key), f'{path}.{key}' if path else key)
    elif before != after:
        yield path, before, after


def _changes(a, b):
    """(tables with rows added, with rows gone, {(table, path): (was, is)} of every figure that moved) between two readings."""
    added = {t for t in b for k in b[t] if k not in a[t]}
    gone = {t for t in a for k in a[t] if k not in b[t]}
    moved = {(t, p): (u, v) for t in a for k in a[t] if k in b[t] for p, u, v in _moved(a[t][k], b[t][k])}
    return added, gone, moved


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


# ── create an invoice ─────────────────────────────────────────────────

def test_deleting_the_unposted_invoice_puts_stock_balance_and_ledger_back(world):
    """The whole database, read before the invoice exists and after finish deletes it."""
    from apps.accounts.services.ledger_balance import update_org_balances
    from apps.transactions.models import Invoice, InvoiceLine
    from apps.transactions.services.pricing.totals_compute import recalculate_totals
    customer, item = world
    client, person = _client()
    # A customer in use, as the shipped one is: an earlier sale, and more once owed than this
    # exercise adds. (With no other sale, sales.last_sale_amount keeps the deleted invoice's:
    # ledger_balance.update_org_balances writes it only when there is a last sale.)
    earlier = Invoice.objects.create(customer_id=customer.pk, finance={'sales_tax_rate': 0})
    InvoiceLine.objects.create(invoice=earlier, quantity={'active': 1}, price={'unit': 20, 'precision': 2}, cost={'unit': 0})
    recalculate_totals(earlier.pk, 'invoice')
    customer.refresh_from_db()
    customer.financial = {**(customer.financial or {}),
                          'customer': {**((customer.financial or {}).get('customer') or {}), 'credit': {'high': 5000}}}
    customer.save()
    update_org_balances(customer)            # its figures computed once, as any customer in use has them
    _note_once(client)                       # the first finish leaves its empty list on the contact
    before = _rows()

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

    done = _command(client, 'create-invoice', 'finish')
    assert [(r['model'], r['id']) for r in done['deleted']] == [('invoice', made['id'])] and done['kept'] == []
    added, gone, moved = _changes(before, _rows())
    assert gone == set() and added <= HISTORY
    sequence = {m for m in moved if m[0] == 'settings' and m[1].startswith('config.sequences.invoice')}
    assert {m: v for m, v in moved.items() if m not in sequence} == {}, 'a figure did not go back'
    assert sequence, 'the invoice number is spent'
    assert 'gl_journals' not in added


def _note_once(client):
    _command(client, 'capture-time', 'start')
    _command(client, 'capture-time', 'finish')


def test_an_action_and_its_time_are_gone_at_finish(world):
    client, person = _client()
    _note_once(client)
    before = _rows()
    made = _command(client, 'capture-time', 'start')['made']
    out = 1797000000000
    r = client.post(f'/wcapi/action/{made["id"]}/clock_change/',
                    {'dt_in': out - 3600000, 'dt_out': out, 'percent_active': 100, 'reason': ''}, format='json')
    assert r.status_code == 200, r.content
    times = _read(client, made)['config']['times']
    assert len(times['entries']) == 1 and times['total_elapsed_ms'] == 3600000
    _command(client, 'capture-time', 'finish')
    added, gone, moved = _changes(before, _rows())
    assert gone == set() and added <= HISTORY
    assert {m for m in moved if not m[1].startswith('config.sequences')} == set()


# ── start and finish ──────────────────────────────────────────────────

@pytest.mark.parametrize('server, database', [('live', 'demo'), ('demo', 'live'), ('training', 'training')])
def test_the_server_refuses_outside_demo_data(world, demo_data, settings, server, database):
    from apps.transactions.models import Invoice
    client, _ = _client()
    settings.DATA_SET_KIND = server
    demo_data.refresh_from_db()
    demo_data.config = {**demo_data.config, 'data_set': {'kind': database}}
    demo_data.save()
    for verb in ('start', 'finish'):
        assert _command(client, 'create-invoice', verb, status=403)['error']['code'] == 'demo_only'
    assert not Invoice.objects.exists()


def test_a_closed_browser_is_cleaned_up_by_the_next_start(world):
    from apps.transactions.models import Invoice
    client, person = _client()
    first = _command(client, 'create-invoice', 'start')['made']
    second = _command(client, 'create-invoice', 'start')
    assert second['kept'] == [] and list(Invoice.objects.values_list('pk', flat=True)) == [second['made']['id']]
    person.refresh_from_db()
    assert [r['id'] for r in person.prefs['exercise']['records']] == [second['made']['id']] != [first['id']]


def test_another_persons_exercise_is_left_alone(world):
    from apps.transactions.models import Invoice
    (one, _), (two, _) = _client(n=1), _client(n=2)
    theirs = _command(one, 'create-invoice', 'start')['made']
    _command(two, 'create-invoice', 'start')
    _command(two, 'create-invoice', 'finish')
    assert list(Invoice.objects.values_list('pk', flat=True)) == [theirs['id']]


def test_a_record_the_door_will_not_delete_is_named_and_kept_on_the_list(world, monkeypatch):
    from apps.core.services import delete
    client, person = _client()
    made = _command(client, 'create-invoice', 'start')['made']
    real = delete.delete_record
    posted = lambda *a, **k: (_ for _ in ()).throw(Refused(409, 'delete_refused', 'It is posted.'))  # noqa: E731
    monkeypatch.setattr(delete, 'delete_record', posted)
    assert _command(client, 'create-invoice', 'finish')['kept'] == [{**made, 'reason': 'It is posted.'}]
    again = _command(client, 'create-invoice', 'start')
    assert again['kept'] == [{**made, 'reason': 'It is posted.'}]
    monkeypatch.setattr(delete, 'delete_record', real)
    assert len(_command(client, 'create-invoice', 'finish')['deleted']) == 2


def test_a_role_that_may_not_delete_is_refused_before_anything_is_made(world):
    from apps.transactions.models import Invoice
    client, _ = _client(role='sales')
    said = _command(client, 'create-invoice', 'start', status=403)
    assert said['error']['code'] == 'exercise_needs_delete' and not Invoice.objects.exists()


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
