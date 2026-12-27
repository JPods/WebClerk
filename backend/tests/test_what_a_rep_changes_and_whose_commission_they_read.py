"""What a rep changes, and whose commission a rep reads.

A rep changes orders, but no invoice and no order that has an invoice (Q624, Bill 2026-12-24). A rep
views cost and margin (Q741, Bill 2026-12-26: "They are responsible for selling with viable margins")
and their own commission, nobody else's (Q571), and edits none of the three: they are the company's to
set. The server holds what a rep edits whatever a stored role list says."""
import copy
import importlib
import json

import pytest

from apps.core.models import Setting
from apps.core.services import access
from apps.orgs.models import OrgBase
from apps.transactions.models import Invoice, InvoiceLine, Order, OrderLine, Quote, QuoteLine
from tests.command_roles import login, rep_of, run, shipped_access  # noqa: F401  the fixture
from tests.shipped_reports import BACKEND

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('shipped_access')]
KINDS = {'quote': (Quote, QuoteLine), 'order': (Order, OrderLine), 'invoice': (Invoice, InvoiceLine)}
BUNDLES = ('init-bundle.json', 'settings-bundle.json', 'demo-bundle.json', '../settings-bundle.json')


def _entry(rep_id, rate, amount):
    return {'rep_id': rep_id, 'rep_ida': f'R{rep_id}', 'name': f'Rep {rep_id}', 'rate_pct': rate, 'split_pct': 100,
            'level_factor': 1, 'effective_rate': rate, 'basis': 'revenue', 'amount': amount}


def _commission(*entries):
    return {'reps': list(entries), 'total': sum(e['amount'] for e in entries), 'basis': 'revenue', 'accrued': False}


@pytest.fixture
def desk():
    """A rep, their customer, and a second rep."""
    customer = OrgBase.objects.create(org_type='customer', company='Mine Co', security_level=1)
    person, client = rep_of(customer)
    other = OrgBase.objects.create(org_type='rep', company='Other Rep', security_level=1)
    return {'client': client, 'mine': person.rep_id, 'other': other.pk, 'customer': customer}


def _document(desk, model, commission=None, **more):
    """A document of the rep's with one line: 2 at 50, which cost 30."""
    header, line = KINDS[model]
    doc = header.objects.create(customer_id=desk['customer'].pk, rep_id=desk['mine'], security_level=1,
                                finance={'sales_tax_rate': 0}, commission=commission or {}, **more)
    row = line.objects.create(**{model: doc}, line_number=1, quantity={'active': 2, 'remaining': 2}, commission=commission or {},
                              price={'unit': 50.0, 'precision': 2}, cost={'unit': 30.0})
    return doc, row


def _put(client, model, doc, **body):
    doc.refresh_from_db()
    return client.put(f'/wcapi/{model}/{doc.pk}/', {'version': doc.version, **body}, format='json')


def _record(client, model, pk):
    return client.get(f'/wcapi/{model}/{pk}/').json()['data']['record']


# ── a rep edits no commission ──

@pytest.mark.parametrize('model', ['quote', 'order'])
def test_a_rep_sets_no_commission_on_a_line(desk, model):
    doc, line = _document(desk, model, _commission(_entry(desk['mine'], 5, 5.0)))
    held = copy.deepcopy(line.commission)
    for sent in ({'basis': 'margin'}, {'reps': [{**_entry(desk['mine'], 100, 0), 'basis': 'margin'}]}):
        answer = _put(desk['client'], model, doc, lines=[{'id': line.pk, 'commission': sent, '_dirty': True}])
        assert answer.status_code == 403 and 'lines.commission.' in answer.json()['message'], answer.content
        line.refresh_from_db()
        assert line.commission == held
    # Nor on a line they add.
    answer = _put(desk['client'], model, doc, lines=[{'item': {'description': 'x'}, 'quantity': {'active': 1},
                                                      'commission': {'basis': 'margin'}, '_dirty': True}])
    assert answer.status_code == 403 and doc.lines.count() == 1


@pytest.mark.parametrize('model', ['quote', 'order'])
def test_nor_on_the_document_and_the_answer_says_so(desk, model):
    doc, _line = _document(desk, model, _commission(_entry(desk['mine'], 5, 5.0)))
    held = copy.deepcopy(doc.commission)
    answer = _put(desk['client'], model, doc, attention='Ann', commission={'basis': 'margin', 'reps': [_entry(desk['mine'], 100, 9.0)]})
    assert answer.status_code == 200 and 'commission' in str(answer.json()['data'].get('messages') or answer.json()), answer.content
    doc.refresh_from_db()
    assert doc.commission == held and doc.attention == 'Ann'


def test_the_server_holds_it_whatever_the_stored_list_says(desk):
    setting = Setting.objects.get(purpose='wc:model', parent_model='order')
    setting.config['access']['sets']['our_reps'] = ['attention', 'lines.commission.basis', 'lines.commission.reps', 'commission.basis', 'lines.cost.unit']
    setting.config['access']['roles']['rep']['edit'] = ['@our_reps', 'commission.reps']
    setting.save()
    access.clear_cache()
    assert access.model_access('order')['rep']['edit'] == ['attention']
    doc, line = _document(desk, 'order', _commission(_entry(desk['mine'], 5, 5.0)))
    assert _put(desk['client'], 'order', doc, lines=[{'id': line.pk, 'commission': {'basis': 'margin'}, '_dirty': True}]).status_code == 403


def test_an_employee_still_sets_it(desk):
    doc, line = _document(desk, 'order', _commission(_entry(desk['mine'], 5, 5.0)))
    answer = _put(login('sales')[1], 'order', doc, lines=[{'id': line.pk, '_dirty': True,
                                                           'commission': {'basis': 'revenue', 'reps': [_entry(desk['mine'], 10, 0)]}}])
    assert answer.status_code == 200, answer.content
    line.refresh_from_db()
    assert line.commission['reps'][0]['rate_pct'] == 10


# ── a rep reads their own commission ──

@pytest.mark.parametrize('model', list(KINDS))
def test_a_rep_reads_their_own_entry_and_no_other(desk, model):
    both = _commission(_entry(desk['mine'], 5, 5.0), _entry(desk['other'], 7.25, 7.25))
    doc, _line = _document(desk, model, both)
    record = _record(desk['client'], model, doc.pk)
    for part in (record, *record['lines']):
        assert [e['rep_id'] for e in part['commission']['reps']] == [desk['mine']] and part['commission']['reps'][0]['amount'] == 5.0
        assert 'total' not in part['commission']                       # less their own, it is the other's
    rows = desk['client'].get(f'/wcapi/{model}/').json()['data']['results']
    assert '7.25' not in json.dumps([rows, record]) and '12.25' not in json.dumps([rows, record])
    whole = _record(login('sales')[1], model, doc.pk)
    assert whole['commission']['total'] == 12.25 and len(whole['commission']['reps']) == 2


@pytest.mark.parametrize('model', list(KINDS))
def test_a_commission_that_is_all_theirs_is_served_with_its_total_and_one_of_others_not_at_all(desk, model):
    own, _line = _document(desk, model, _commission(_entry(desk['mine'], 5, 5.0)))
    assert _record(desk['client'], model, own.pk)['commission']['total'] == 5.0
    others, _line = _document(desk, model, _commission(_entry(desk['other'], 7.25, 7.25)))
    record = _record(desk['client'], model, others.pk)
    assert record['commission'] == {'reps': []} and record['lines'][0]['commission'] == {'reps': []}


def test_the_answer_to_a_save_carries_no_more_than_the_read(desk):
    doc, _line = _document(desk, 'order', _commission(_entry(desk['mine'], 5, 5.0), _entry(desk['other'], 7.25, 7.25)))
    answer = _put(desk['client'], 'order', doc, attention='Ann')
    assert answer.status_code == 200 and '7.25' not in str(answer.content) and '12.25' not in str(answer.content)


def test_rows_are_not_chosen_or_summed_by_a_commission_that_is_not_all_theirs(desk):
    _document(desk, 'order', _commission(_entry(desk['other'], 7.25, 7.25)))
    client = desk['client']
    assert client.get('/wcapi/order/', {'commission.total__gt': 7}).status_code == 400
    assert client.get('/wcapi/order/', {'ordering': 'commission.total'}).status_code == 400
    card = client.post('/wcapi/_manage/', {'action': 'dd_card_metrics', 'params': {'model': 'order', 'metrics': [
        {'agg': 'sum', 'field': 'commission.total', 'label': 'Commission'}]}}, format='json')
    assert card.status_code == 403 and card.json()['error']['code'] == 'field_not_viewable'


# ── a rep changes no invoice, and no order that has one ──

def test_a_rep_changes_no_invoice(desk):
    doc, line = _document(desk, 'invoice', status='planned')
    client = desk['client']
    for body in ({'status': 'released'}, {'refs': {'tags': ['x']}}, {'lines': [{'id': line.pk, 'quantity': {'active': 9}, '_dirty': True}]}):
        answer = _put(client, 'invoice', doc, **body)
        doc.refresh_from_db(); line.refresh_from_db()
        assert doc.status == 'planned' and not (doc.refs or {}).get('tags') and line.quantity['active'] == 2, (body, answer.content)
        assert answer.status_code == 403, (body, answer.content)
    assert run(client, 'invoice', doc.pk, 'recalc').status_code == 403
    assert client.get(f'/wcapi/invoice/{doc.pk}/').json()['data']['may_edit'] is False
    assert _put(login('sales')[1], 'invoice', doc, attention='Sales').status_code == 200


@pytest.mark.parametrize('invoice_status', ['planned', 'void'])
def test_a_rep_changes_no_order_that_has_an_invoice(desk, invoice_status):
    client, (doc, line) = desk['client'], _document(desk, 'order')
    assert _put(client, 'order', doc, attention='Before').status_code == 200
    assert client.get(f'/wcapi/order/{doc.pk}/').json()['data']['may_edit'] is True
    # Another rep's invoice, which this rep is not shown, counts as well.
    Invoice.objects.create(parent_model='order', parent_id=doc.pk, status=invoice_status)
    for answer in (_put(client, 'order', doc, attention='After'),
                   _put(client, 'order', doc, lines=[{'id': line.pk, 'quantity': {'active': 9}, '_dirty': True}]),
                   run(client, 'order', doc.pk, 'recalc')):
        assert answer.status_code == 403 and answer.json()['error']['code'] == 'order_has_invoices', answer.content
    doc.refresh_from_db(); line.refresh_from_db()
    assert doc.attention == 'Before' and line.quantity['active'] == 2
    seen = client.get(f'/wcapi/order/{doc.pk}/').json()['data']
    assert seen['record']['id'] == doc.pk and seen['may_edit'] is False
    assert _put(login('sales')[1], 'order', doc, attention='Sales').status_code == 200


def test_an_edit_scope_written_with_or_is_read_as_a_scope_is(desk):
    setting = Setting.objects.get(purpose='wc:model', parent_model='quote')
    setting.config['access']['roles']['rep']['edit_scope'] = copy.deepcopy(access.REP_SCOPES['quote']['scope'])
    setting.save()
    access.clear_cache()
    named = Quote.objects.create(rep_id=desk['mine'], security_level=1)
    assert _put(desk['client'], 'quote', named, attention='Ann').status_code == 200
    assert run(desk['client'], 'quote', named.pk, 'recalc').status_code == 200


# ── what ships, and what a stored definition becomes ──

@pytest.mark.parametrize('name', BUNDLES)
def test_no_shipped_rep_edits_a_cost_a_margin_a_commission_or_an_invoice(name):
    for row in json.loads((BACKEND / name).read_text())['settings']:
        held = (row.get('config') or {}).get('access') or {}
        rep = (held.get('roles') or {}).get('rep')
        if row['purpose'] == 'wc:model' and isinstance(rep, dict):
            edits = access.expand_sets(rep.get('edit') or [], held.get('sets') or {})
            assert not [p for p in edits if access.is_held(p, row['parent_model'], access.figures_held_from('rep', row['parent_model'], 'edit'))
                        or p.startswith('shipping.costs')], (name, row['parent_model'])      # Q742: nor freight cost
            assert row['parent_model'] != 'invoice' or edits == []


def _migration():
    return importlib.import_module('apps.core.migrations.0119_rep_sees_their_documents_and_reports')


def test_the_migration_points_the_reps_lists_as_ruled_and_leaves_a_companys_own():
    step = _migration().rep_figures
    leaves = ['ida', 'cost.unit', 'commission.total', 'lines.commission.basis', 'lines.quantity.cancel']
    older = {'all_less_cost_margin': ['ida', 'commission.total', 'lines.commission.basis']}
    ruled = {'all_less_cost_margin_commission': ['ida', 'lines.quantity.cancel']}

    def held(view, edit, sets):
        return {'access': {'sets': {'all': leaves, 'all_less_private': ['ida', 'cost.unit'], **sets},
                           'roles': {'admin': {'view': ['@all'], 'edit': ['@all']}, 'rep': {'view': view, 'edit': edit}}}}
    done = held(['@all'], ['@all_less_cost_margin_commission'], ruled)
    for was in (held(['@all_less_cost_margin'], ['@all_less_cost_margin'], older), held(['@all'], ['@all'], {}),
                # An edit set made before a leaf was added is made again from 'all'.
                held(['@all'], ['@all_less_cost_margin_commission'], {'all_less_cost_margin_commission': ['ida']}), done):
        assert step('order', was) == (done, {})
    assert step('order', held(['@all_less_cost_margin'], [], older))[0] == held(['@all'], [], {})
    own = held(['@ours'], ['ida', '@all_less_private', 'commission.reps'], {'ours': ['ida']})
    assert step('order', own) == (own, {'view': ['@ours'], 'edit': ['@all_less_private', 'commission.reps']})
    names = {'access': {'roles': {'rep': {'view': ['id', 'totals'], 'edit': []}}}}                # a list of fields, no sets
    assert step('order', names) == (names, {'view': ['id', 'totals']})
    names['access']['roles']['rep']['view'].append('cost')
    assert step('order', names) == (names, {})


def test_the_migration_adds_cost_and_margin_to_the_item_list_that_shipped_without_them():
    step = _migration().rep_figures
    sets = {'all': ['ida', 'cost.last', 'cost.log', 'margin_pct'], 'sales_view': ['ida']}
    config = {'access': {'sets': sets, 'roles': {'rep': {'view': ['@sales_view'], 'edit': []}}}}
    ruled, left = step('item', config)
    assert ruled == {'access': {'sets': sets, 'roles': {'rep': {'view': ['@sales_view', 'cost.last', 'margin_pct'], 'edit': []}}}}
    assert left == {} and step('item', ruled) == (ruled, {})


@pytest.mark.parametrize('name', BUNDLES)
def test_a_shipped_rep_views_every_cost_and_margin_of_an_item_and_a_sale(name):
    fields = {'item': {'cost', 'margin_pct', 'margin_velocity'}, 'order': {'cost'}, 'quote': {'cost'}, 'invoice': {'cost'}}
    for row in json.loads((BACKEND / name).read_text())['settings']:
        key, acc = row.get('parent_model'), (row.get('config') or {}).get('access') or {}
        rep = (acc.get('roles') or {}).get('rep') if row['purpose'] == 'wc:model' else None
        if key not in fields or not rep:
            continue
        sets = acc.get('sets') or {}
        figures = [p for p in sets.get('all') or sorted(fields[key]) if access.figure_kind(p) in ('cost', 'margin') and p != 'cost.log']
        lacks = set(figures) - set(access.expand_sets(rep['view'], sets))
        assert figures and not lacks, (name, key, sorted(lacks))


def test_the_migration_empties_the_shipped_invoice_edits_and_prints_what_a_company_wrote(capsys):
    from django.apps import apps
    step = _migration().rep_changes_no_invoice
    shipped = {'access': {'roles': {'rep': {'view': ['id'], 'edit': ['refs.tags', 'status']}}}}
    assert step(shipped)['access']['roles']['rep'] == {'view': ['id'], 'edit': []}
    own = {'access': {'roles': {'rep': {'view': ['id'], 'edit': ['status', 'attention']}}}}
    assert step(own) == own

    invoice = Setting.objects.get(purpose='wc:model', parent_model='invoice')
    invoice.config['access']['roles']['rep']['edit'] = ['status', 'attention']
    report = Setting.objects.get(purpose='wc:model', parent_model='report')
    report.config['access']['roles']['rep'] = {'view': ['id']}
    for setting in (invoice, report):
        Setting.objects.filter(pk=setting.pk).update(config=setting.config)
    _migration().forward(apps, None)
    said = capsys.readouterr().out
    assert "core.0119 invoice: the company's own rep edit list is left alone" in said
    assert "core.0119 report: the company's own rep block is left alone" in said and 'names no scope' in said
    for setting in (invoice, report):
        assert Setting.objects.get(pk=setting.pk).config == setting.config
    access.clear_cache()
    assert access.model_access('invoice')['rep']['edit'] == []                      # held by the server all the same


# ── cost and margin: a rep views them, edits none, and nobody outside the company reads them ──

@pytest.mark.parametrize('model', list(KINDS))
def test_a_rep_reads_cost_and_margin_and_a_portal_login_neither(desk, model):
    doc, _line = _document(desk, model, shipping={'costs': {'actual': 41.17, 'customer': 55.0}})
    record = _record(desk['client'], model, doc.pk)
    assert (record['totals']['cost'], record['totals']['margin']) == (60.0, 40.0)      # 2 at 30, sold at 50
    assert record['lines'][0]['cost']['unit'] == 30.0 and record['shipping']['costs']['actual'] == 41.17
    # Read from inside, and chosen by.
    assert [r['id'] for r in desk['client'].get(f'/wcapi/{model}/', {'totals__cost__gte': 59}).json()['data']['results']] == [doc.pk]
    portal = login('customer', customer=desk['customer'])[1]
    shown = _record(portal, model, doc.pk)
    assert shown['id'] == doc.pk
    assert not {'cost', 'margin', 'margin_pc'} & set(shown.get('totals') or {})
    assert not any(line.get('cost') or {'cost', 'margin'} & set(line.get('totals') or {}) for line in shown.get('lines') or [])


@pytest.mark.parametrize('role', ['customer', 'buyer', 'vendor', 'manufacturer', 'assignee'])
def test_the_rule_still_holds_every_figure_from_everyone_outside(role):
    assert {'cost', 'margin', 'commission', 'process', 'freight', 'landed'} == access.figures_held_from(role, 'order') == access.figures_held_from(role, 'order', 'edit')


@pytest.mark.parametrize('model', ['quote', 'order'])
@pytest.mark.parametrize('leaf', ['freight', 'actual', 'customer'])
def test_a_rep_reads_freight_cost_on_their_own_document_and_saves_none(desk, model, leaf):
    doc, _line = _document(desk, model)
    held = copy.deepcopy(doc.shipping)
    answer = _put(desk['client'], model, doc, attention='Ann', shipping={'costs': {leaf: 77.5}})
    assert answer.status_code == 200 and 'Not saved' in str(answer.content) and f'shipping.costs.{leaf}' in str(answer.content), answer.content
    doc.refresh_from_db()
    assert doc.attention == 'Ann' and doc.shipping['costs'].get(leaf) == held['costs'].get(leaf)
    assert 'costs' in _record(desk['client'], model, doc.pk)['shipping']
    assert _put(login('sales')[1], model, doc, shipping={'costs': {leaf: 77.5}}).status_code == 200
    doc.refresh_from_db()
    assert doc.shipping['costs'][leaf] == 77.5


def test_a_rep_sets_no_cost_on_a_line_and_the_servers_stands(desk):
    doc, line = _document(desk, 'order')
    answer = _put(desk['client'], 'order', doc, lines=[{'id': line.pk, 'cost': {'unit': 1}, 'quantity': {'active': 3}, '_dirty': True}])
    assert answer.status_code == 200 and 'Not saved: the cost' in str(answer.content), answer.content
    line.refresh_from_db()
    assert line.cost['unit'] == 30.0 and line.quantity['active'] == 3


def test_a_line_picked_with_the_servers_own_cost_saves_without_a_word_about_it(desk):
    """The screen shows a rep the cost of the item they pick and sends it with the new line (Q741)."""
    from tests.conftest import ItemFactory
    item = ItemFactory(cost={'standard': 45}, price={'retail': 100}, security_level=1)
    doc, _line = _document(desk, 'order')
    for unit, said in ((45, False), (12, True)):
        answer = _put(desk['client'], 'order', doc, lines=[{'id': -1, 'line_number': 2, 'item': {'item_id': item.pk}, '_dirty': True,
                                                            'quantity': {'active': 1}, 'price': {'unit': 100}, 'cost': {'unit': unit}}])
        assert answer.status_code == 200 and ('Not saved: the cost' in str(answer.content)) is said, (unit, answer.content)
    assert {row.cost['unit'] for row in doc.lines.exclude(pk=_line.pk)} == {45.0}
