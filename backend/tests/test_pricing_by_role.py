"""What each role is told while pricing (audit S2-105; Bill, 2026-12-25, Q628): a rep or an agent
gets price and discount, for customers they may see, and never the company's cost or margin; an
employee gets cost and margin where their view list on item names them."""
import json

import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact, Setting
from apps.core.services import access
from apps.core.services.door import Actor
from apps.orgs.models import Customer, OrgBase
from apps.products.services import price_resolver as pr

pytestmark = pytest.mark.django_db

COST = {'unit_cost', 'cost_basis', 'unit', 'basis'}
MARGIN = {'margin_pct', 'margin_floor', 'below_margin_floor'}


def _grant(model, role, block):
    setting = Setting.objects.get(purpose='wc:model', parent_model=model)
    config = json.loads(json.dumps(setting.config))
    config['access']['roles'][role] = {'edit': [], 'scope': {}, 'create': False, 'delete': False, **block}
    setting.config = config
    setting.save(update_fields=['config'])
    access.clear_cache()


@pytest.fixture
def grants():
    """As the shipped bundle has them: sales and agent see every item leaf; a rep's item list
    names margin_pct, and their customers are their own."""
    _grant('item', 'sales', {'view': ['@all']})
    _grant('customer', 'sales', {'view': ['@all']})
    _grant('item', 'rep', {'view': ['id', 'price.retail', 'margin_pct', 'cost.last']})
    _grant('customer', 'rep', {'view': ['id'], 'scope': {'rep_id__in': '$user.org_ids.rep'}})
    yield
    access.clear_cache()


@pytest.fixture
def item():
    from tests.conftest import ItemFactory
    it = ItemFactory()
    it.price = {'base': 100, 'retail': 100, 'wholesale': 75, 'distributor': 60, 'sample': 50}
    it.cost = {'standard': 40, 'last': 45}
    it.save()
    return it


@pytest.fixture
def people(grants):
    rep_org = OrgBase.objects.create(company='Rep Co', org_type='rep')
    other = OrgBase.objects.create(company='Other Rep', org_type='rep')
    made = {role: Contact.objects.create(email=f'{role}@example.com', role=role, is_staff=True)
            for role in ('admin', 'sales', 'agent')}
    made['rep'] = Contact.objects.create(email='rep@example.com', role='rep', is_staff=True, rep=rep_org)
    made['mine'] = Customer.objects.create(company='Mine', price_level='wholesale', security_level=1)
    made['theirs'] = Customer.objects.create(company='Theirs', price_level='distributor', security_level=1)
    Customer.objects.filter(pk=made['mine'].pk).update(rep_id=rep_org.pk)
    Customer.objects.filter(pk=made['theirs'].pk).update(rep_id=other.pk)
    return made


def _run(user, action, params):
    client = APIClient()
    client.force_authenticate(user=user)
    return client.post('/wcapi/_manage/', {'action': action, 'params': params}, format='json')


def _names(value):
    if isinstance(value, dict):
        return set(value) | {n for v in value.values() for n in _names(v)}
    return {n for v in value for n in _names(v)} if isinstance(value, list) else set()


@pytest.mark.parametrize('role', ['rep', 'agent'])
def test_a_rep_and_an_agent_price_a_line_without_cost_or_margin(role, people, item):
    response = _run(people[role], 'price_lines',
                    {'items': [{'item_id': item.pk, 'qty': 1}], 'customer_id': people['mine'].pk})
    assert response.status_code == 200, response.content
    data = response.json()['data']
    price = data['lines'][0]['price']
    assert (price['price'], price['list_price'], price['discount_amount']) == (75.0, 100.0, 25.0)
    assert not _names(data) & (COST | MARGIN)


@pytest.mark.parametrize('role', ['sales', 'admin'])
def test_an_employee_whose_item_list_names_them_sees_both(role, people, item):
    response = _run(people[role], 'price_lines',
                    {'items': [{'item_id': item.pk, 'qty': 1}], 'customer_id': people['theirs'].pk})
    line = response.json()['data']['lines'][0]
    assert (line['price']['price'], line['price']['unit_cost'], line['cost']['unit']) == (60.0, 45.0, 45.0)
    assert line['price']['margin_pct'] == 25.0


def test_an_employee_whose_item_list_does_not_name_them_sees_neither(people, item):
    _grant('item', 'sales', {'view': ['id', 'price.retail']})
    response = _run(people['sales'], 'price_lines', {'items': [{'item_id': item.pk}]})
    assert response.status_code == 200
    assert not _names(response.json()['data']) & (COST | MARGIN)


def test_a_rep_gets_no_price_for_another_reps_customer(people, item):
    params = {'items': [{'item_id': item.pk}], 'customer_id': people['theirs'].pk}
    response = _run(people['rep'], 'price_lines', params)
    assert response.status_code == 404 and '60' not in str(response.json().get('data'))
    assert _run(people['rep'], 'price_lines', {**params, 'customer_id': None}).status_code == 200


@pytest.mark.parametrize('action', ['resolve_price', 'resolve_cost', 'get_price_matrix'])
def test_the_uncalled_pricing_actions_are_admins(action, people, item):
    assert [_run(people[r], action, {'item_id': item.pk}).status_code
            for r in ('rep', 'agent', 'sales', 'admin')] == [403, 403, 403, 200]


def test_each_answer_hides_the_cost_whoever_is_let_in(people, item):
    """The role table is one gate; the answers keep to the ruling by themselves."""
    from apps.core.services.door import Refused
    rep = Actor(user=people['rep'], kind='user', source='command')
    for answer in (pr.price_answer(rep, item.pk, customer_id=people['mine'].pk),
                   pr.cost_answer(rep, item.pk), pr.get_price_matrix(rep, item.pk)):
        assert not _names(answer) & (COST | MARGIN | {'cost'})
    with pytest.raises(Refused) as refused:
        pr.price_answer(rep, item.pk, customer_id=people['theirs'].pk)
    assert refused.value.status == 404


@pytest.mark.parametrize('sent,held', [({}, 45.0), ({'cost': {'unit': 12}}, 12.0)])
def test_a_line_priced_without_its_cost_is_saved_with_it(sent, held, people, item, model_defaults):
    """An agent's new line sends no cost, having been shown none; the server puts the item's on it."""
    from apps.core.services.new import new_record
    from apps.core.services.save import save_record
    from apps.transactions.models import Quote
    agent = Actor(user=people['agent'], kind='user', source='wcapi')
    quote = Quote.objects.get(pk=new_record(agent, 'quote', {}).obj_id)
    save_record(agent, {'id': quote.pk, 'version': quote.version, 'lines': [
        {'id': -1, '_dirty': True, 'item': {'item_id': item.pk}, 'quantity': {'active': 1},
         'price': {'unit': 100}, **sent}]}, model_key='quote')
    assert quote.lines.get().cost['unit'] == held
