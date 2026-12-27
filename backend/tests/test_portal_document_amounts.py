"""What a person outside the company reads of the amounts on their own documents.

A customer's console said Balance due $0.00 and called every invoice Paid: the lists a new
installation gives the customer and the buyer named no `totals` leaf, and the screen read a missing
amount as 0. They are given the amounts a customer is entitled to (access.PORTAL_TOTALS) and no
cost, margin, commission or process comment (Q562, Q571, Q628).
"""
import importlib
import json
import secrets
from pathlib import Path

import pytest
from django.test import Client
from tests.utils import sign_in

from apps.core.models import Contact, Setting
from apps.core.services import access
from apps.orgs.models import OrgBase
from apps.transactions.models import Invoice, Order, OrderLine, Purchase, Quote

pytestmark = pytest.mark.django_db
BACKEND = Path(__file__).resolve().parents[1]
MIGRATION = 'apps.core.migrations.0116_portal_reads_their_amounts'

#: Written out here, not read from the code.
GRANTED = {'amount', 'discount', 'taxable', 'tax', 'shipping', 'other', 'finance_charge', 'total',
           'received', 'paid', 'adjusted', 'balance', 'cash_state'}
WITHHELD = {'cost', 'margin', 'margin_pc', 'custom', 'freight', 'duty', 'handling', 'vat', 'unallocated'}
TOTALS = {'amount': 100.0, 'discount': 0.0, 'taxable': 100.0, 'tax': 8.25, 'shipping': 12.0, 'other': 0.0,
          'finance_charge': 0.0, 'total': 120.25, 'cost': 60.0, 'margin': 40.0, 'margin_pc': 40.0, 'received': 20.0,
          'adjusted': 0.0, 'paid': 0.0, 'balance': 100.25, 'cash_state': 'partial', 'custom': {'note': 'inside'}}
SOLD = {'invoice': Invoice, 'order': Order, 'quote': Quote}
PROCESS = {'process': [{'mgs': 'staff only', 'user': 'x', 'time': 1}], 'public': []}


def _as_installed(*models):
    """The access a new installation starts with (seed_model_definitions)."""
    for model in models:
        setting = Setting.objects.get(purpose='wc:model', parent_model=model, is_active=True)
        Setting.objects.filter(pk=setting.pk).update(config={**setting.config, 'access': access.default_access(model)})
    access.clear_cache()


def _client(role, name=None, **org):
    user = Contact.objects.create_user(email=f'{name or role}@amounts.test', password=secrets.token_urlsafe(16), username='',
                                       name_first=role, name_last='Person', role=role, **org)
    client = Client()
    sign_in(client, user)
    return client


def _get(client, path):
    answer = client.get(f'/wcapi/{path}')
    assert answer.status_code == 200, answer.content
    return answer.json()['data']


def _leaves(value, path=''):
    if isinstance(value, dict):
        return {leaf for k, v in value.items() for leaf in _leaves(v, f'{path}.{k}' if path else k)} or {path}
    if isinstance(value, list):
        return {leaf for v in value for leaf in _leaves(v, path)} or {path}
    return {path}


@pytest.mark.parametrize('role', ['customer', 'buyer'])
@pytest.mark.parametrize('model', sorted(SOLD))
def test_they_read_the_amounts_on_their_own_document_and_no_company_figure(role, model):
    _as_installed(model)
    mine = OrgBase.objects.create(company='Acme', org_type='customer', security_level=1)
    theirs = OrgBase.objects.create(company='Globex', org_type='customer', security_level=1)
    own, other = [SOLD[model].objects.create(customer_id=org.pk, security_level=1) for org in (mine, theirs)]
    for doc in (own, other):
        SOLD[model].objects.filter(pk=doc.pk).update(totals=TOTALS, comments=PROCESS)
    client = _client(role, customer_id=mine.pk)

    listed = _get(client, f'{model}/?limit=50')['results']
    assert [r['id'] for r in listed] == [own.pk]                       # the other customer's is not returned
    assert _get(client, f'{model}/{other.pk}/')['record'] is None
    for record in (listed[0], _get(client, f'{model}/{own.pk}/')['record']):
        assert record['totals'] == {k: TOTALS[k] for k in GRANTED}
        assert not [leaf for leaf in _leaves(record) if access.figure_kind(leaf)]


def test_what_is_granted_and_what_is_withheld_is_every_leaf_of_the_totals():
    from apps.core.services.field_leaves import model_leaves
    assert set(access.PORTAL_TOTALS) == {f'totals.{k}' for k in GRANTED}
    for model in SOLD:
        held = {leaf.split('.')[1] for leaf in model_leaves(model)['leaves'] if leaf.startswith('totals.')}
        assert held - GRANTED == WITHHELD, model


@pytest.mark.parametrize('name', ['init-bundle.json', 'settings-bundle.json', 'demo-bundle.json'])
def test_every_shipped_file_gives_a_customer_and_a_buyer_the_same_amounts(name):
    found = 0
    for setting in json.loads((BACKEND / name).read_text())['settings']:
        if setting.get('purpose') != 'wc:model' or setting.get('parent_model') not in SOLD:
            continue
        acc = setting['config']['access']
        for role in ('customer', 'buyer'):
            reached = access.expand_sets(acc['roles'][role]['view'], acc.get('sets') or {})
            assert set(access.PORTAL_TOTALS) <= set(reached), (setting['parent_model'], role)
            found += 1
    assert found == 6


@pytest.mark.parametrize('role', ['vendor', 'manufacturer'])
def test_a_supplier_reads_the_total_of_their_own_purchase(role):
    """As init-bundle.json ships it: the seed gives a supplier no block of its own."""
    shipped = next(s for s in json.loads((BACKEND / 'init-bundle.json').read_text())['settings']
                   if s.get('purpose') == 'wc:model' and s.get('parent_model') == 'purchase')
    setting = Setting.objects.get(purpose='wc:model', parent_model='purchase', is_active=True)
    Setting.objects.filter(pk=setting.pk).update(config={**setting.config, 'access': shipped['config']['access']})
    access.clear_cache()
    mine, theirs = [OrgBase.objects.create(company=c, org_type=role, security_level=1) for c in ('Bolt', 'Nut')]
    own, _ = [Purchase.objects.create(security_level=1, **{f'{role}_id': org.pk}) for org in (mine, theirs)]
    Purchase.objects.filter(pk=own.pk).update(totals=TOTALS)
    rows = _get(_client(role, **{f'{role}_id': mine.pk}), 'purchase/?limit=20')['results']
    assert [r['id'] for r in rows] == [own.pk]
    assert rows[0]['totals'] == {'total': 120.25}


# ── core 0116, on a stored definition ─────────────────────────────────────────────────────────

IDENTITY = ['id', 'ida', 'status', 'dt_created']


def _migrated(model, acc):
    return importlib.import_module(MIGRATION).with_the_amounts(model, acc)


def test_the_migration_adds_the_amounts_to_the_lists_the_release_wrote():
    order = [*IDENTITY, 'attention', 'dt_needed', 'ship_via', 'purpose', 'lines.item.item_id', 'lines.quantity.active']
    for model, was in (('invoice', IDENTITY), ('quote', IDENTITY), ('order', order)):
        acc = {'sets': {'all': ['id']}, 'roles': {r: {'view': list(was), 'edit': [], 'scope': {'x': 1}}
                                                  for r in ('customer', 'buyer', 'vendor')}}
        after, _ = _migrated(model, acc)
        for role in ('customer', 'buyer'):
            assert after['roles'][role] == {'view': [*was, *access.PORTAL_TOTALS], 'edit': [], 'scope': {'x': 1}}
        assert after['roles']['vendor'] == acc['roles']['vendor'] and after['sets'] == acc['sets']
        assert _migrated(model, after)[0] == after                     # once is enough


def test_the_migration_completes_the_shipped_quote_set_on_the_role_and_not_in_the_set():
    acc = {'sets': {'customer_view': ['id', 'totals.total']}, 'roles': {'customer': {'view': ['@customer_view'], 'edit': []}}}
    after, _ = _migrated('quote', acc)
    assert after['sets'] == acc['sets']
    assert set(access.PORTAL_TOTALS) <= set(access.expand_sets(after['roles']['customer']['view'], after['sets']))


@pytest.mark.parametrize('view, sets', [
    (['@our_customers'], {'our_customers': ['id', 'ida']}),            # a set the company named
    (['id', 'ida'], {}),                                               # a list the company cut
    ([*IDENTITY, 'attention'], {}),                                    # a list the company wrote
    (['@customer_view'], {'customer_view': ['id', 'ida']}),            # the shipped set, amounts taken out
])
def test_the_migration_leaves_what_the_company_wrote_and_says_so(view, sets):
    acc = {'sets': sets, 'roles': {'customer': {'view': view, 'edit': []}}}
    after, notes = _migrated('invoice', acc)
    assert after == acc
    assert len(notes) == 1 and 'left as the company wrote it' in notes[0]


def test_the_migration_writes_the_stored_definitions_and_only_those():
    from django.apps import apps as registry
    before = {}
    for setting in Setting.objects.filter(purpose='wc:model'):
        if setting.parent_model in SOLD:
            acc = {'roles': {'customer': {'view': IDENTITY, 'edit': [], 'scope': {}}}} if setting.parent_model != 'order' else {}
            Setting.objects.filter(pk=setting.pk).update(config={**setting.config, 'access': acc})
        else:
            before[setting.pk] = setting.config
    importlib.import_module(MIGRATION).forward(registry, None)
    assert {s.pk: s.config for s in Setting.objects.filter(pk__in=before)} == before
    for model in ('invoice', 'quote'):
        stored = Setting.objects.get(purpose='wc:model', parent_model=model, is_active=True).config['access']
        assert set(access.PORTAL_TOTALS) <= set(stored['roles']['customer']['view'])
    assert Setting.objects.get(purpose='wc:model', parent_model='order', is_active=True).config['access'] == {}


# ── A record another person has open ──────────────────────────────────────────────────────────

def _order_never_totalled_by_line():
    """An order as the sample company ships it: the header's totals are stored, its lines' are not."""
    order = Order.objects.create(security_level=1)
    for n, (qty, unit) in enumerate(((12, 8.95), (12, 34.95)), start=1):
        OrderLine.objects.create(order=order, line_number=n, quantity={'active': qty}, price={'unit': unit, 'precision': 2},
                                 cost={'unit': 1.0, 'precision': 2})
    OrderLine.objects.filter(order=order).update(totals={})
    Order.objects.filter(pk=order.pk).update(totals={**TOTALS, 'amount': 526.8, 'total': 526.8, 'balance': 526.8})
    return order


def _stored(order):
    return (list(Order.objects.filter(pk=order.pk).values('totals', 'version', 'dt_modified')),
            list(OrderLine.objects.filter(order=order).order_by('pk').values('totals', 'version', 'dt_modified', 'price', 'quantity')))


def test_the_second_reader_of_a_held_order_gets_every_lines_amount_and_nothing_stored_moves():
    from django.core.cache import cache
    cache.clear()
    order = _order_never_totalled_by_line()
    before = _stored(order)
    holder, reader = _client('admin', 'holder'), _client('admin', 'reader')
    held = [c.post(f'/wcapi/order/{order.pk}/hold/', {}, content_type='application/json').json()['data']['result']['mine']
            for c in (holder, reader)]
    assert held == [True, False]
    for client in (holder, reader):
        record = _get(client, f'order/{order.pk}/')['record']
        assert {line['line_number']: line['totals']['amount'] for line in record['lines']} == {1: 107.4, 2: 419.4}
        assert record['totals']['total'] == 526.8
    assert _stored(order) == before
    cache.clear()


def test_a_line_with_stored_totals_is_answered_as_stored():
    order = _order_never_totalled_by_line()
    first = OrderLine.objects.filter(order=order).order_by('line_number').first()
    OrderLine.objects.filter(pk=first.pk).update(totals={'amount': 99.0})
    lines = {line['line_number']: line['totals'] for line in _get(_client('admin'), f'order/{order.pk}/')['record']['lines']}
    assert lines[1] == {'amount': 99.0} and lines[2]['amount'] == 419.4


@pytest.mark.parametrize('branch, bad', [('price', {'unit': 10, 'precision': 'two'}), ('cost', {'unit': 1, 'precision': 'two'}),
                                         ('price', ['ten'])])
@pytest.mark.parametrize('allocations, others', [
    ({}, {'amount': 107.4}), ({'shipping': 10}, {'amount': 107.4}), ({'discount_percent': 10}, {'amount': 96.72}),
    ({'discount_amount': 5}, None)])                      # an amount shared over lines one of which is unknown
def test_a_document_with_a_line_that_cannot_be_read_opens(caplog, branch, bad, allocations, others):
    order = _order_never_totalled_by_line()
    Order.objects.filter(pk=order.pk).update(allocations=allocations)
    lines = list(OrderLine.objects.filter(order=order).order_by('line_number'))
    OrderLine.objects.filter(pk=lines[1].pk).update(**{branch: bad})
    record = _get(_client('admin'), f'order/{order.pk}/')['record']
    served = {line['line_number']: line['totals'] for line in record['lines']}
    assert record['totals']['total'] == 526.8 and served[2] == {}
    assert served[1].get('amount') == (others or {}).get('amount')
    assert not {'shipping', 'tax', 'total', 'other'} & set(served[1])      # shares of the document are not known
    assert str(lines[1].pk) in caplog.text and 'cannot be worked out' in caplog.text


def test_figures_worked_out_for_the_answer_pass_the_roles_projection():
    from apps.core.services.field_projection import filter_response_data
    from apps.core.services.door import Actor
    from apps.transactions.services.browser_totals import line_totals_not_stored
    _as_installed('order')
    order = _order_never_totalled_by_line()
    worked = line_totals_not_stored(order, list(order.lines.all()))
    assert all('cost' in t and 'margin' in t for t in worked.values())
    me = Contact.objects.create(email='c@amounts.test', role='customer')
    out = filter_response_data(Actor(user=me), 'order', {'id': order.pk, 'lines': [{'totals': t} for t in worked.values()]})
    assert not [leaf for leaf in _leaves(out) if access.figure_kind(leaf)]


def test_a_document_whose_totals_cannot_be_worked_out_leaves_the_amount_missing():
    order = Order.objects.create(security_level=1, allocations={'shipping': 10})
    line = OrderLine.objects.create(order=order, line_number=1, line_type='product', quantity={'active': 1}, price={'unit': 5})
    OrderLine.objects.filter(pk=line.pk).update(line_type='tax', totals={})       # nothing to carry the shipping
    assert _get(_client('admin'), f'order/{order.pk}/')['record']['lines'][0]['totals'] == {}
