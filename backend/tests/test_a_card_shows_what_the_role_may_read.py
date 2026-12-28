"""A dashboard card answers with what its viewer's role may read, and nothing more (Q572).

A card's figures are held to the rule the record reads are held to: a figure on a field the role
does not view is refused by name, a card on a model the role does not view is refused, and the
rows are the ones the role's list shows. The cards Setting is served without what would be refused,
so a dashboard offers each login only the cards it can fill.
"""
import json

import pytest

from apps.core.models import Contact, Setting
from apps.core.services.access import EMPLOYEE_ROLES
from apps.orgs.models import OrgBase
from apps.transactions.models import Invoice, Order, Quote
from tests.command_roles import login, rep_of, shipped_access  # noqa: F401  the fixture
from tests.shipped_reports import dd_cards

DD_CARD_CONFIG = dd_cards()

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('shipped_access')]

#: A row's security_level: 0 is unpublished, which no role but admin's lists show.
SEEN = {'security_level': 1}
TOTALS = {'total': 381.7, 'cost': 229.02, 'margin': 152.68, 'margin_pc': 40.0, 'balance': 100.0}


def _manage(client, action, params=None):
    return client.post('/wcapi/_manage/', {'action': action, 'params': params or {}}, format='json')


def _card(client, name, config=DD_CARD_CONFIG):
    """What the card named ``name`` in ``config`` answers, asked as the dashboard asks it."""
    card = config['cards'][name]
    if card.get('server_action'):
        return _manage(client, card['server_action'], card.get('filters'))
    return _manage(client, 'dd_card_metrics', {'model': name, **{k: card[k] for k in
                                               ('filters', 'metrics', 'distribution') if k in card}})


def _figures(response):
    assert response.status_code == 200, response.content
    return {m['label']: m['value'] for m in response.json()['data']['metrics']}


def _served(client):
    answer = client.get('/wcapi/setting/', {'purpose': 'wc:dd_card', 'limit': 5})
    assert answer.status_code == 200, answer.content
    row, = answer.json()['data']['results']
    return row['config']


@pytest.fixture
def cards(db):
    Setting.objects.filter(purpose='wc:dd_card').delete()
    row = Setting(name='dd_card:base', purpose='wc:dd_card', config=DD_CARD_CONFIG)
    row._setting_create_authorized = True
    row.save()
    return row


@pytest.fixture
def mine():
    return OrgBase.objects.create(org_type='customer', company='Mine Co', status='active', **SEEN)


@pytest.fixture
def rep(mine):
    """A rep's client: one customer, one contact and one of each document are theirs, one is not."""
    person, client = rep_of(mine)
    theirs = OrgBase.objects.create(org_type='customer', company='Theirs Co', status='active', **SEEN)
    for model in (Quote, Order, Invoice):
        model.objects.create(customer_id=mine.pk, rep_id=person.rep_id, totals=TOTALS, **SEEN)
        model.objects.create(customer_id=theirs.pk, totals=TOTALS, **SEEN)
    Contact.objects.create(email='buyer@mine.example', customer_id=mine.pk, **SEEN)
    Contact.objects.create(email='buyer@theirs.example', customer_id=theirs.pk, **SEEN)
    return client


@pytest.fixture
def no_figures(rep):
    """A company that holds cost and margin from its reps, by a view list of its own."""
    from apps.core.services import access
    for model in ('order', 'quote', 'invoice', 'customer'):
        setting = Setting.objects.get(purpose='wc:model', parent_model=model)
        acc = setting.config['access']
        acc['sets']['our_view'] = [p for p in acc['sets']['all'] if access.figure_kind(p) not in ('cost', 'margin')]
        acc['roles']['rep']['view'] = ['@our_view']
        if acc['roles']['rep']['edit']:                 # nobody edits what they do not see
            acc['roles']['rep']['edit'] = ['@our_view']
        setting.save()
    access.clear_cache()
    return rep


# ── cost and margin ──

@pytest.mark.parametrize('metric', [
    {'field': 'totals.cost', 'agg': 'sum', 'label': 'Cost'},
    {'field': 'totals.margin', 'agg': 'avg', 'label': 'Margin'},
    {'agg': 'margin_pct', 'fields': ['totals.total', 'totals.cost'], 'label': 'Margin'},
    {'agg': 'pct', 'fields': ['totals.cost', 'totals.total'], 'label': 'Share'},
    {'field': 'id', 'agg': 'count', 'label': 'Count', 'filters': {'totals__margin_pc__gte': 30}},
    {'field': 'id', 'agg': 'count', 'label': 'Count', 'exclude': {'totals__cost__gt': 200}},
])
@pytest.mark.parametrize('model', ['order', 'quote', 'invoice'])
def test_a_role_that_views_neither_is_refused_a_figure_made_from_cost_or_margin(no_figures, model, metric):
    answer = _manage(no_figures, 'dd_card_metrics', {'model': model, 'metrics': [metric]})
    assert answer.status_code == 403, answer.content
    assert answer.json()['error']['code'] == 'field_not_viewable'
    assert '229' not in answer.content.decode() and '40.0' not in answer.content.decode()


@pytest.mark.parametrize('params', [
    {'filters': {'totals__cost__gte': 229}},
    {'exclude': {'totals__margin_pc__lt': 40}},
    {'filters': {'customer__financial__customer__margin__pct__gte': 1}},
    {'distribution': {'field': 'totals.margin_pc', 'buckets': [10], 'labels': ['<10', '>10']}},
    {'distribution': {'field': 'totals.margin_pc', 'type': 'category', 'labels': ['40.0']}},
])
def test_nor_may_the_cards_own_rows_or_buckets_be_chosen_by_them(no_figures, params):
    answer = _manage(no_figures, 'dd_card_metrics', {
        'model': 'order', 'metrics': [{'field': 'id', 'agg': 'count', 'label': 'Count'}], **params})
    assert answer.status_code == 403, answer.content
    assert answer.json()['error']['code'] == 'field_not_viewable'


def test_a_model_the_role_does_not_view_is_refused_not_counted_as_none(rep):
    answer = _manage(rep, 'dd_card_metrics', {'model': 'cash', 'metrics': [
        {'field': 'id', 'agg': 'count', 'label': 'Count'}]})
    assert answer.status_code == 403 and answer.json()['error']['code'] == 'model_not_viewable'


@pytest.mark.parametrize('role', ['admin', 'sales', 'agent'])
def test_who_reads_cost_on_the_order_reads_it_on_the_card(role):
    """The agent with them: it reads cost and margin as staff does (Q670)."""
    Order.objects.create(totals=TOTALS, **SEEN)
    figures = _figures(_card(login(role)[1], 'order'))
    assert figures['Cost'] == pytest.approx(229.02) and figures['Margin'] == pytest.approx(40.0)


def test_a_rep_reads_them_on_their_own_rows(rep):
    """Q741, Bill 2026-12-26: "reps can see cost and margins"."""
    figures = _figures(_card(rep, 'order'))
    assert (figures['Count'], figures['Cost'], figures['Margin']) == (1, pytest.approx(229.02), pytest.approx(40.0))


# ── the cards a login is offered ──

@pytest.mark.parametrize('role', ['rep', 'agent', 'sales', 'warehouse', 'admin'])
def test_every_card_offered_can_be_filled(cards, role):
    client = login(role)[1]
    config = _served(client)
    assert config['cards']
    refused = {name: answer.json()['message'] for name in config['cards']
               if (answer := _card(client, name, config)).status_code != 200}
    assert refused == {}


def test_a_role_that_views_neither_is_offered_the_order_card_without_them(cards, no_figures):
    rep = no_figures
    card = _served(rep)['cards']['order']
    assert [m['label'] for m in card['metrics']] == ['Count', 'Value'] and 'distribution' not in card
    assert 'totals.cost' not in json.dumps(_served(rep)) and 'margin' not in json.dumps(_served(rep))
    assert _figures(_card(rep, 'order', _served(rep))) == {'Count': 1, 'Value': pytest.approx(381.7)}


def test_a_rep_is_offered_no_card_on_a_model_they_do_not_read(cards, rep):
    offered = set(_served(rep)['cards'])
    assert {'order', 'invoice', 'quote', 'customer', 'contact'} <= offered
    assert not offered & {'rep', 'cash', 'vendor', 'purchase', 'ledger', 'gl_journal', 'pending', 'email', 'dbsr_health'}


def test_the_offer_follows_the_access_data_not_the_name_of_the_role(cards, rep):
    from apps.core.services import access
    definition = Setting.objects.get(purpose='wc:model', parent_model='rep')
    config = json.loads(json.dumps(definition.config))
    config['access']['roles']['rep'] = {'view': ['id', 'company', 'status'], 'edit': [], 'scope': {},
                                        'create': False, 'delete': False}
    definition.config = config
    definition.save()
    access.clear_cache()
    assert 'rep' in _served(rep)['cards']


def test_an_employee_is_offered_the_cards_as_they_are_kept(cards):
    assert _served(login('admin')[1]) == DD_CARD_CONFIG


# ── the summaries ──

def test_a_rep_counts_their_own_customers_and_contacts(rep):
    assert _figures(_manage(rep, 'get_customer_summary')) == {'Count': 1, 'Active': 1, 'Prospect': 0, 'Inactive': 0}
    contacts = _figures(_manage(rep, 'get_contact_health'))
    assert contacts['Count'] == 2          # their customer's contact, and themselves
    assert contacts['No Email'] == 0


def test_a_rep_is_refused_the_reps_card(rep):
    answer = _manage(rep, 'get_rep_summary')
    assert answer.status_code == 403 and answer.json()['error']['code'] == 'model_not_viewable'


@pytest.mark.parametrize('role', [r for r in EMPLOYEE_ROLES if r != 'superuser'])
def test_an_employee_counts_every_customer(mine, role):
    OrgBase.objects.create(org_type='customer', company='Lead Co', status='prospect', **SEEN)
    assert _figures(_manage(login(role)[1], 'get_customer_summary')) == {
        'Count': 2, 'Active': 1, 'Prospect': 1, 'Inactive': 0}


@pytest.mark.parametrize('role', ['customer', 'buyer', 'vendor', 'manufacturer', 'assignee'])
def test_a_portal_login_runs_no_card(role, mine):
    client = login(role, customer=mine)[1]
    for action in ('dd_card_metrics', 'get_customer_summary', 'get_contact_health', 'get_rep_summary'):
        assert _manage(client, action, {'model': 'order', 'metrics': []}).status_code == 403, action
