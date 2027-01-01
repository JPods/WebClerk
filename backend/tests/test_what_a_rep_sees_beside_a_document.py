"""Beside a document a rep sees what is related to it and the reports they may print; what their role
does not view, the browser is told and does not ask for (Q571, Q572, Q626)."""
import importlib
import json

import pytest

from apps.core.constants.model_registry import MODEL_REGISTRY
from apps.core.models import Report, Setting
from apps.core.services import access
from apps.orgs.models import OrgBase
from apps.transactions.models import Invoice, Order, Quote
from tests.command_roles import login, rep_of, shipped_access  # noqa: F401  the fixture
from tests.shipped_reports import BACKEND

#: A row's security_level: 0 is unpublished, which no role but admin's lists show.
SEEN = {'security_level': 1}
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('shipped_access')]


@pytest.fixture
def reports(db):
    Report.objects.all().delete()
    for ida, name, template in (('T-CONFIRM', 'Order Confirmation', 'order_confirmation'),
                                ('T-PICK', 'Pick Ticket', 'pick_ticket'), ('T-COST', 'Job Cost', '')):
        Report.objects.create(ida=ida, name=name, target_model='order', output_type='print', is_active=True,
                              config={'template': template} if template else {}, **SEEN)


def _results(client, model, **params):
    answer = client.get(f'/wcapi/{model}/', params)
    assert answer.status_code == 200, answer.content
    return answer.json()['data']['results']


def _permissions(client):
    answer = client.get('/wcapi/_permissions/')
    assert answer.status_code == 200, answer.content
    return answer.json()['data']['models']


# ── the Report menu ──

def test_the_menu_asks_and_a_rep_is_listed_the_reports_they_may_print(reports):
    rows = _results(login('rep')[1], 'report', target_model='order', is_active=True, limit=200)
    assert [r['ida'] for r in rows] == ['T-CONFIRM']
    assert rows[0]['name'] == 'Order Confirmation' and rows[0]['output_type'] == 'print'


def test_the_company_says_which_reports_a_rep_prints(reports, monkeypatch):
    from apps.core.services import company_profile
    held = {'rep_single_record': ['T-PICK']}
    monkeypatch.setattr(company_profile, 'company_config', lambda section: held)
    client = login('rep')[1]
    assert [r['ida'] for r in _results(client, 'report', target_model='order')] == ['T-PICK']
    held['rep_single_record'] = []
    assert _results(client, 'report', target_model='order') == []


def test_a_rep_changes_no_report(reports):
    client = login('rep')[1]
    row = Report.objects.get(ida='T-CONFIRM')
    assert client.put(f'/wcapi/report/{row.pk}/', {'name': 'Mine'}, format='json').status_code == 403
    assert client.post('/wcapi/report/', {}, format='json').status_code == 403
    assert Report.objects.count() == 3 and not Report.objects.filter(name='Mine').exists()


def test_an_employee_is_listed_every_report_and_a_portal_login_none(reports):
    assert len(_results(login('sales')[1], 'report', target_model='order')) == 3
    assert not (login('customer')[1].get('/wcapi/report/').json().get('data') or {}).get('results')


def test_every_shipped_file_carries_the_reps_block_on_reports():
    for name in ('init-bundle.json', 'settings-bundle.json', 'demo-bundle.json'):
        row, = [s for s in json.loads((BACKEND / name).read_text())['settings']
                if s['purpose'] == 'wc:model' and s['parent_model'] == 'report']
        assert row['config']['access']['roles']['rep'] == access.REP_REPORT_BLOCK, name


def test_the_migration_adds_the_block_and_leaves_a_companys_own():
    added = importlib.import_module('apps.core.migrations.0119_rep_sees_their_documents_and_reports').rep_lists_reports
    assert added({'access': {'roles': {'admin': {}}}})['access']['roles']['rep'] == access.REP_REPORT_BLOCK
    for block in ({'view': ['id'], 'scope': {'ida': 'X'}}, {'view': ['id']}):      # with a scope or without
        own = {'access': {'roles': {'rep': block}}}
        assert added(own) == own
    assert added({}) == {}


# ── related records ──

def test_a_rep_reads_the_documents_made_from_theirs():
    mine = OrgBase.objects.create(org_type='customer', company='Mine Co', **SEEN)
    person, client = rep_of(mine)
    own = {'customer_id': mine.pk, 'rep_id': person.rep_id}
    quote = Quote.objects.create(**own, **SEEN)
    order = Order.objects.create(parent_model='quote', parent_id=quote.pk, **own, **SEEN)
    Order.objects.create(parent_model='quote', parent_id=quote.pk, **SEEN)      # neither the rep's nor their customer's
    invoice = Invoice.objects.create(parent_model='order', parent_id=order.pk, **own, **SEEN)
    assert [r['id'] for r in _results(client, 'order', parent_model='quote', parent_id=quote.pk)] == [order.pk]
    assert [r['id'] for r in _results(client, 'invoice', parent_model='order', parent_id=order.pk)] == [invoice.pk]


# ── what the browser is told ──

def _hold_figures_from(role, model):
    from apps.core.models import Setting
    setting = Setting.objects.get(purpose='wc:model', parent_model=model)
    acc = setting.config['access']
    acc['sets']['our_view'] = [p for p in acc['sets']['all'] if access.figure_kind(p) not in ('cost', 'margin')]
    acc['roles'][role]['view'] = ['@our_view']
    if acc['roles'][role]['edit']:                      # nobody edits what they do not see
        acc['roles'][role]['edit'] = ['@our_view']
    setting.save()
    access.clear_cache()


def test_the_browser_is_told_of_every_model_whether_the_role_views_it():
    models = _permissions(login('rep')[1])
    assert set(models) == set(MODEL_REGISTRY)
    assert {m for m in ('order', 'invoice', 'quote', 'customer', 'contact', 'item', 'report') if models[m]['view']} == {
        'order', 'invoice', 'quote', 'customer', 'contact', 'item', 'report'}
    assert not any(models[m]['view'] for m in ('cash', 'receipt', 'purchase', 'workorder', 'ledger', 'item_xref',
                                               'term', 'rep'))
    assert models['document']['view'] and not models['document']['edit']            # the checklists there are (Q744)
    assert models['document']['purposes'] == ['checklist'] and 'purposes' not in models['order']    # and is told so


@pytest.mark.parametrize('model', ['order', 'quote', 'invoice'])
def test_the_browser_is_told_whether_the_role_views_cost_and_margin(model):
    figures = {'totals.cost', 'totals.margin', 'lines.totals.cost', 'lines.totals.margin'}
    for role in ('rep', 'sales'):                                                   # Q741: a rep as well
        assert figures <= set(_permissions(login(role)[1])[model]['view_fields']), role
    _hold_figures_from('rep', model)
    assert not figures & set(_permissions(login('rep')[1])[model]['view_fields'])


def test_the_browser_is_told_which_comments_a_role_reads_on_every_model():
    """A Log row's Comments panel was an empty frame: of a model whose leaves are not sent, the browser was told of no
    channel it may show (live walk 2027-01-01). Only the comments' leaves are added: the answer stays short."""
    models = _permissions(login('admin')[1])
    for model in ('log', 'project', 'cash'):
        assert 'comments.process.mgs' in models[model]['view_fields'], model
        assert all(f.startswith('comments.') for f in models[model]['view_fields'] + models[model]['edit_fields']), model
    rep = _permissions(login('rep')[1])
    assert rep['cash']['view_fields'] == rep['cash']['edit_fields'] == []             # a model it does not view


def test_employees_and_a_superuser_are_told_too():
    sales = _permissions(login('sales')[1])
    assert sales['setting']['view'] is True and 'purposes' not in sales['document']
    superuser = _permissions(login('admin', is_superuser=True)[1])
    assert set(superuser) == set(MODEL_REGISTRY) and all(m['view'] for m in superuser.values())


# ── who ties a rep to a customer or a document ──

def _put(client, model, row, **body):
    row.refresh_from_db()
    return client.put(f'/wcapi/{model}/{row.pk}/', {'version': row.version, **body}, format='json')


@pytest.mark.parametrize('role', ['admin', 'sales', 'accounting', 'support'])
@pytest.mark.parametrize('model', ['customer', 'order', 'quote'])
def test_an_employee_sets_the_rep_and_clears_it(role, model):
    rep = OrgBase.objects.create(org_type='rep', company='Rep Co', **SEEN)
    customer = OrgBase.objects.create(org_type='customer', company='Mine Co', **SEEN)
    row = customer if model == 'customer' else {'order': Order, 'quote': Quote}[model].objects.create(customer_id=customer.pk, **SEEN)
    answer = _put(login(role)[1], model, row, rep_id=rep.pk)
    assert answer.status_code == 200, answer.content
    row.refresh_from_db()
    assert row.rep_id == rep.pk
    assert _put(login(role)[1], model, row, rep_id={'mode': 'delete'}).status_code == 200     # as the form clears a lookup
    row.refresh_from_db()
    assert row.rep_id is None


@pytest.mark.parametrize('model', ['customer', 'order', 'quote'])
def test_a_rep_neither_gives_a_record_away_nor_takes_one(model):
    mine = OrgBase.objects.create(org_type='customer', company='Mine Co', **SEEN)
    person, client = rep_of(mine)
    other = OrgBase.objects.create(org_type='rep', company='Other Rep', **SEEN)
    theirs = OrgBase.objects.create(org_type='customer', company='Theirs Co', rep_id=other.pk, **SEEN)
    kind = {'order': Order, 'quote': Quote}.get(model)
    own = mine if kind is None else kind.objects.create(customer_id=mine.pk, rep_id=person.rep_id, **SEEN)
    foreign = theirs if kind is None else kind.objects.create(customer_id=theirs.pk, rep_id=other.pk, **SEEN)
    for row, wanted, kept in ((own, other.pk, person.rep_id), (own, {'mode': 'delete'}, person.rep_id),
                              (foreign, person.rep_id, other.pk)):
        answer = _put(client, model, row, rep_id=wanted)
        assert answer.status_code in (403, 404), answer.content
        row.refresh_from_db()
        assert row.rep_id == kept


@pytest.mark.parametrize('role', ['customer', 'buyer'])
def test_a_portal_login_sets_no_rep(role):
    rep = OrgBase.objects.create(org_type='rep', company='Rep Co', **SEEN)
    customer = OrgBase.objects.create(org_type='customer', company='Mine Co', **SEEN)
    order = Order.objects.create(customer_id=customer.pk, **SEEN)
    client = login(role, customer=customer)[1]
    for model, row in (('customer', customer), ('order', order)):
        _put(client, model, row, rep_id=rep.pk)
        row.refresh_from_db()
        assert row.rep_id is None


def test_the_shipped_forms_carry_the_rep_by_the_standard_lookup():
    """rep_id in the header of the four forms, drawn by the field's own lookup behavior."""
    from apps.core.layouts import designed
    held = {'layouts.json': {m: designed()[m] for m in ('customer', 'order', 'quote', 'invoice')}}
    for name in ('init-bundle.json', 'settings-bundle.json', 'demo-bundle.json'):
        rows = {s['parent_model']: s['config'] for s in json.loads((BACKEND / name).read_text())['settings']
                if s['purpose'] == 'wc:model'}
        held[name] = {m: rows[m]['layout'] for m in ('customer', 'order', 'quote', 'invoice') if m in rows}
    for name, models in held.items():
        for model, layout in models.items():
            header = json.dumps([s for s in layout['form']['default']['sections'] if s.get('type') == 'header'])
            assert '"rep_id"' in header, f'{name}: {model}'
