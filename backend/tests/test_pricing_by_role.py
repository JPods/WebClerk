"""What each role is told while pricing (audit S2-105; Bill, 2026-12-25, Q628): price and
discount for customers they may see, and cost and margin where their view list on item names them:
an employee, an agent (Q670, Bill 2026-12-25: "Q656 Alice needs price and cost, she is like staff")
and a rep (Q741, Bill 2026-12-26: "reps can see cost and margins. They are responsible for selling
with viable margins"). A rep sets cost on a quote or order as sales does (Q742).

Rewritten to Q670 from the reading that priced an agent as a rep: the agent case of
test_a_rep_prices_a_line_without_cost_or_margin moved to the employees' test; the three
"not shown the cost" tests now narrow the agent's item list as they do an employee's, since
the agent is no longer held by name; the clone test's later save does the same; and
test_an_agent_who_sees_the_cost_sets_it_on_a_sell_line_as_an_employee_does is new."""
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
    """Sales and agent see every item leaf, as shipped; this company's own item list for its reps
    names no cost and no margin, and their customers are their own."""
    _grant('item', 'sales', {'view': ['@all']})
    _grant('customer', 'sales', {'view': ['@all']})
    _grant('item', 'rep', {'view': ['id', 'price.retail']})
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


def test_a_rep_whose_item_list_names_neither_prices_a_line_without_cost_or_margin(people, item):
    role = 'rep'
    response = _run(people[role], 'price_lines',
                    {'items': [{'item_id': item.pk, 'qty': 1}], 'customer_id': people['mine'].pk})
    assert response.status_code == 200, response.content
    data = response.json()['data']
    price = data['lines'][0]['price']
    assert (price['price'], price['list_price'], price['discount_amount']) == (75.0, 100.0, 25.0)
    assert not _names(data) & (COST | MARGIN)


def test_no_role_is_named_where_prices_are_answered():
    """Who is priced without cost was a tuple of role names in price_resolver; it is the role data."""
    import inspect
    source = inspect.getsource(pr)
    assert not hasattr(pr, 'PRICED_WITHOUT_COST')
    assert "'rep'" not in source and "'agent'" not in source and 'figures_held_from' in source


@pytest.mark.parametrize('role', ['sales', 'admin', 'agent', 'rep'])
def test_an_employee_an_agent_or_a_rep_whose_item_list_names_them_sees_both(role, people, item):
    _grant('item', 'rep', {'view': ['@all']})                                       # as shipped (Q741)
    Customer.objects.filter(pk=people['theirs'].pk).update(rep_id=people['rep'].rep_id)
    response = _run(people[role], 'price_lines',
                    {'items': [{'item_id': item.pk, 'qty': 1}], 'customer_id': people['theirs'].pk})
    line = response.json()['data']['lines'][0]
    assert (line['price']['price'], line['price']['unit_cost'], line['cost']['unit']) == (60.0, 45.0, 45.0)
    assert line['price']['margin_pct'] == 25.0


@pytest.mark.parametrize('role', ['sales', 'agent'])
def test_an_employee_whose_item_list_does_not_name_them_sees_neither(role, people, item):
    _grant('item', role, {'view': ['id', 'price.retail']})
    response = _run(people[role], 'price_lines', {'items': [{'item_id': item.pk}]})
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


def _saved_line(user, model_key, sent, item, **header):
    """A new document of theirs with one line of 2, saved through the door: (document, line, result)."""
    from apps.core.services.new import new_record
    from apps.core.services.save import save_record
    actor = Actor(user=user, kind='user', source='wcapi')
    doc = new_record(actor, model_key, {}).obj
    result = save_record(actor, {'id': doc.pk, 'version': doc.version, **header, 'lines': [
        {'id': -1, '_dirty': True, 'item': {'item_id': item.pk}, 'quantity': {'active': 2}, **sent}]},
        model_key=model_key)
    doc.refresh_from_db()
    return doc, doc.lines.get(), result


def _narrow(role, *models):
    """The role edits these documents whole, and its item list leaves out three of the four costs."""
    _grant('item', role, {'view': ['id', 'price.retail', 'cost.last']})
    for model in models:
        _grant(model, role, {'view': ['@all'], 'edit': ['@all'], 'create': True})


@pytest.mark.parametrize('role', ['rep', 'agent', 'sales'])
def test_a_sell_line_from_someone_not_shown_the_cost_is_saved_with_it(role, people, item, model_defaults):
    """The stored cost and margin are right whoever typed the line; the sales role here has a narrowed
    item list and is no rep (it stored cost 0 and margin 100%)."""
    _narrow(role, 'quote')
    doc, line, _ = _saved_line(people[role], 'quote', {'price': {'unit': 100}}, item)
    assert line.cost['unit'] == 45.0
    assert (float(line.totals['cost']), float(line.totals['margin'])) == (90.0, 110.0)


@pytest.mark.parametrize('role', ['agent', 'sales'])
def test_a_purchase_line_from_someone_not_shown_the_cost_is_not_saved_at_nothing(role, people, item, model_defaults):
    _narrow(role, 'purchase')
    doc, line, _ = _saved_line(people[role], 'purchase', {}, item)
    assert line.cost['unit'] == 45.0 and float(line.totals['amount']) == 90.0


@pytest.mark.parametrize('cost', [0, 12])
@pytest.mark.parametrize('role', ['rep', 'agent', 'sales'])
def test_a_cost_sent_by_someone_not_shown_it_is_ignored_on_a_sell_line(role, cost, people, item, model_defaults):
    """New line or saved line, zero or not: the server's cost stands, and the save says so."""
    from apps.core.services.save import save_record
    _narrow(role, 'quote')
    doc, line, result = _saved_line(people[role], 'quote', {'price': {'unit': 100}, 'cost': {'unit': cost}}, item)
    assert line.cost['unit'] == 45.0 and float(line.totals['margin']) == 110.0
    assert any('Not saved: the cost' in str(m) for m in result.messages)
    # A cost an employee who sees it put on the line stays when this person saves the line again.
    employee = Actor(user=people['admin'], kind='user', source='wcapi')
    save_record(employee, {'id': doc.pk, 'lines': [
        {'id': line.pk, '_dirty': True, 'cost': {'unit': 30}}]}, model_key='quote')
    save_record(Actor(user=people[role], kind='user', source='wcapi'), {'id': doc.pk, 'lines': [
        {'id': line.pk, '_dirty': True, 'quantity': {'active': 3}, 'cost': {'unit': cost}}]}, model_key='quote')
    line.refresh_from_db()
    assert (line.cost['unit'], line.quantity['active']) == (30, 3)


def test_an_employee_who_sees_the_cost_still_sets_it(people, item, model_defaults):
    _, line, result = _saved_line(people['admin'], 'quote', {'price': {'unit': 100}, 'cost': {'unit': 12}}, item)
    assert line.cost['unit'] == 12 and not any('Not saved: the cost' in str(m) for m in result.messages)


def test_an_agent_who_sees_the_cost_sets_it_on_a_sell_line_as_an_employee_does(people, item, model_defaults):
    """What the code does with a cost an employee types on a sell line: keeps it, where their
    role is shown cost and edits the line's cost. The agent gets the same (Q670; it was dropped
    with a message under Q628). A sell document holds no cost log: nothing is logged."""
    from apps.core.models import Action
    doc, line, result = _saved_line(people['agent'], 'quote', {'price': {'unit': 100}, 'cost': {'unit': 12}}, item)
    assert line.cost['unit'] == 12 and float(line.totals['margin']) == 176.0
    assert not any('Not saved' in str(m) for m in result.messages)
    assert 'log' not in (doc.cost or {}) and not Action.objects.filter(refs__has_key='cost_log').exists()


def test_an_agent_still_types_the_vendors_price_on_a_purchase(people, item, model_defaults):
    _, line, _ = _saved_line(people['agent'], 'purchase', {'cost': {'unit': 12}}, item)
    assert line.cost['unit'] == 12


def test_a_conversion_by_someone_not_shown_the_cost_carries_the_lines_own(people, item, model_defaults):
    """The lines a conversion builds are the server's, not the caller's: a cost an employee set goes on."""
    from apps.core.services.verbs import run_command
    from apps.transactions.models import Order
    doc, line, _ = _saved_line(people['admin'], 'quote', {'price': {'unit': 100}, 'cost': {'unit': 30}},
                               item, customer_id=people['mine'].pk)
    run_command(Actor(user=people['agent'], kind='user', source='wcapi'), 'to_order', 'quote', doc.pk, {})
    assert Order.objects.get().lines.get().cost['unit'] == 30


@pytest.mark.parametrize('role', ['admin', 'agent', 'rep', 'sales'])
def test_a_clone_carries_the_source_lines_cost_whoever_makes_it(role, people, item, model_defaults):
    """The cost on a source line is the server's copy, not a figure the caller typed: it stands, the
    margin is the same for everyone, and nobody is told a cost they never sent was not saved. (An
    agent's clone stored today's item cost, 45, where an admin's stored the line's 30.)"""
    from apps.core.services.record_clone import clone
    if role in ('rep', 'sales'):
        _narrow(role, 'quote')
    if role == 'rep':
        _grant('quote', 'rep', {'view': ['@all'], 'edit': ['@all'], 'create': True, 'scope': {}})
    source, line, _ = _saved_line(people['admin'], 'quote', {'price': {'unit': 100, 'is_fixed': True},
                                                              'cost': {'unit': 30}}, item,
                                  customer_id=people['mine'].pk)
    result = clone(Actor(user=people[role], kind='user', source='wcapi'), 'quote', source)
    copy = type(source).objects.get(pk=result['clone_id'])
    made = copy.lines.get()
    assert made.cost['unit'] == 30
    assert (float(made.totals['cost']), float(made.totals['margin'])) == (60.0, 140.0)
    assert float(copy.totals['margin']) == 140.0
    assert not any('Not saved: the cost' in str(m) for m in result['messages'])
    assert not any(str(name).startswith('lines.cost') for name in result['not_saved'])


@pytest.mark.parametrize('role', ['admin', 'agent', 'rep', 'sales'])
def test_a_clone_carries_the_source_lines_cost_whoever_makes_it(role, people, item, model_defaults):
    """The cost on a source line is the server's copy, not a figure the caller typed: it stands, the
    margin is the same for everyone, and nobody is told a cost they never sent was not saved. (An
    agent's clone stored today's item cost, 45, where an admin's stored the line's 30.)"""
    from apps.core.services.record_clone import clone
    if role in ('rep', 'sales'):
        _narrow(role, 'quote')
    source, line, _ = _saved_line(people['admin'], 'quote', {'price': {'unit': 100, 'is_fixed': True},
                                                              'cost': {'unit': 30}}, item,
                                  customer_id=people['mine'].pk)
    result = clone(Actor(user=people[role], kind='user', source='wcapi'), 'quote', source)
    copy = type(source).objects.get(pk=result['clone_id'])
    made = copy.lines.get()
    assert made.cost['unit'] == 30
    assert (float(made.totals['cost']), float(made.totals['margin'])) == (60.0, 140.0)
    assert float(copy.totals['margin']) == 140.0
    assert not any('Not saved: the cost' in str(m) for m in result['messages'])


def test_a_cost_typed_on_a_clones_lines_later_is_still_the_callers(people, item, model_defaults):
    """Only the clone's own save carries the server's cost: the next save by someone not shown the
    cost (here an agent whose item list leaves it out) is judged as ever."""
    from apps.core.services.record_clone import clone
    from apps.core.services.save import save_record
    source, _, _ = _saved_line(people['admin'], 'quote', {'price': {'unit': 100, 'is_fixed': True},
                                                           'cost': {'unit': 30}}, item, customer_id=people['mine'].pk)
    _narrow('agent', 'quote')
    agent = Actor(user=people['agent'], kind='user', source='wcapi')
    copy = type(source).objects.get(pk=clone(agent, 'quote', source)['clone_id'])
    line = copy.lines.get()
    result = save_record(agent, {'id': copy.pk, 'lines': [{'id': line.pk, '_dirty': True, 'cost': {'unit': 1}}]},
                         model_key='quote')
    line.refresh_from_db()
    assert line.cost['unit'] == 30 and any('Not saved: the cost' in str(m) for m in result.messages)


# ── A new line's cost is the server's unless someone who may set it typed one ─────────────────
# Coordinator, 2026-12-25, on the owner's standing rule (the server is the source of the
# authoritative figures; the browser previews): a new line saved with no cost stored cost 0 and
# full margin for anyone shown cost. It replaces
# test_a_sell_line_sent_without_a_cost_by_someone_shown_it_is_stored_without_one, which held that.

def _as_the_rule_leaves(model, role):
    """The role works this document whole, less what the rulings hold from it (access.as_ruled)."""
    setting = Setting.objects.get(purpose='wc:model', parent_model=model)
    config = json.loads(json.dumps(setting.config))
    config['access']['roles'][role] = {'view': ['@all'], 'edit': ['@all'], 'scope': {}, 'edit_scope': {},
                                       'create': True, 'delete': False}
    config['access'] = access.as_ruled(model, config['access'])[0]
    setting.config = config
    setting.save(update_fields=['config'])
    access.clear_cache()


#: (sent cost, role) → the unit cost stored; the item's own cost is 45.
SETS_COST = ('admin', 'sales', 'agent')
SENT = [({}, 'none'), ({'cost': {'unit': 12}}, 12), ({'cost': {'unit': 0}}, 0)]


@pytest.mark.parametrize('sent, typed', SENT, ids=['no cost', 'typed 12', 'typed 0'])
@pytest.mark.parametrize('role', ['admin', 'sales', 'agent', 'rep'])
def test_a_new_sell_lines_cost_is_the_items_unless_one_who_may_set_it_typed_one(role, sent, typed, people, item, model_defaults):
    if role in ('rep', 'sales'):
        _as_the_rule_leaves('quote', role)
    _, line, result = _saved_line(people[role], 'quote', {'price': {'unit': 100}, **sent}, item)
    unit = typed if (typed != 'none' and role in SETS_COST) else 45.0
    assert line.cost['unit'] == unit
    assert (float(line.totals['amount']), float(line.totals['cost']), float(line.totals['margin'])) == \
        (200.0, 2 * unit, 200.0 - 2 * unit)
    told = any('Not saved: the cost' in str(m) for m in result.messages)
    assert told == (role == 'rep' and typed != 'none')


@pytest.mark.parametrize('sent, typed', SENT, ids=['no cost', 'typed 12', 'typed 0'])
@pytest.mark.parametrize('role', ['admin', 'sales', 'agent', 'rep'])
def test_a_new_work_order_lines_cost_is_the_items_unless_one_who_may_set_it_typed_one(role, sent, typed, people, item, model_defaults):
    """A rep makes no work order (the door stamps a rep's own documents with rep_id, which a work
    order has not), so the rep here adds its line to one an employee made."""
    from apps.core.services.new import new_record
    from apps.core.services.save import save_record
    if role in ('rep', 'sales'):
        _as_the_rule_leaves('workorder', role)
    doc = new_record(Actor(user=people['admin'], kind='user', source='wcapi'), 'workorder', {}).obj
    if role == 'rep' and typed != 'none':
        # Outside the sell documents an unpermitted cost is refused, not dropped: the rule leaves a
        # rep no cost leaf to edit here, and the door says so. Nothing is saved.
        from apps.core.services.door import Refused
        with pytest.raises(Refused) as refused:
            save_record(Actor(user=people[role], kind='user', source='wcapi'), {'id': doc.pk, 'lines': [
                {'id': -1, '_dirty': True, 'item': {'item_id': item.pk}, 'quantity': {'active': 2}, **sent}]},
                model_key='workorder')
        assert refused.value.status == 403 and 'lines.cost.unit' in str(refused.value) and not doc.lines.exists()
        return
    result = save_record(Actor(user=people[role], kind='user', source='wcapi'), {'id': doc.pk, 'lines': [
        {'id': -1, '_dirty': True, 'item': {'item_id': item.pk}, 'quantity': {'active': 2}, **sent}]},
        model_key='workorder')
    line = doc.lines.get()
    unit = typed if (typed != 'none' and role in SETS_COST) else 45.0
    assert line.cost['unit'] == unit
    assert float(line.totals['cost']) == 2 * unit


def test_a_saved_lines_cost_is_not_filled_again(people, item, model_defaults):
    """Only a new line is filled: a later save that names no cost leaves the stored one, typed 0 too."""
    from apps.core.services.save import save_record
    doc, line, _ = _saved_line(people['admin'], 'quote', {'price': {'unit': 100}, 'cost': {'unit': 0}}, item)
    save_record(Actor(user=people['agent'], kind='user', source='wcapi'), {'id': doc.pk, 'lines': [
        {'id': line.pk, '_dirty': True, 'quantity': {'active': 3}}]}, model_key='quote')
    line.refresh_from_db()
    assert (line.cost['unit'], line.quantity['active']) == (0, 3)


def test_the_cost_the_screen_previews_is_the_cost_the_save_fills(people, item, model_defaults):
    """price_lines (what the browser shows and sends) and the save's fill are one function, resolve_cost."""
    answer = _run(people['admin'], 'price_lines', {'items': [{'item_id': item.pk, 'qty': 2}]}).json()['data']['lines'][0]
    _, line, _ = _saved_line(people['admin'], 'quote', {'price': {'unit': 100}}, item)
    assert answer['price']['unit_cost'] == answer['cost']['unit'] == line.cost['unit'] == float(pr.resolve_cost(item.pk).unit)


@pytest.mark.parametrize('role', ['admin', 'agent'])
def test_clone_recalc_and_reprice_leave_the_filled_cost_as_it_is(role, people, item, model_defaults):
    """None of them works a cost out for itself: a clone carries the source line's, recalc and
    reprice read the line's stored cost. So the one figure, resolve_cost at the line's birth, stands."""
    from apps.core.services.record_clone import clone
    from apps.core.services.verbs import run_command
    actor = Actor(user=people[role], kind='user', source='wcapi')
    doc, line, _ = _saved_line(people[role], 'quote', {'price': {'unit': 100}}, item, customer_id=people['mine'].pk)
    copy = type(doc).objects.get(pk=clone(actor, 'quote', doc)['clone_id']).lines.get()
    assert copy.cost['unit'] == 45.0 and float(copy.totals['margin']) == float(line.totals['margin'])
    run_command(actor, 'recalc', 'quote', doc.pk, {})
    run_command(actor, 'recalc', 'quote_line', line.pk, {})
    run_command(actor, 'reprice', 'quote_line', line.pk, {})
    line.refresh_from_db()
    assert line.cost['unit'] == 45.0
    assert float(line.totals['cost']) == 90.0
    assert float(line.totals['margin']) == float(line.totals['amount']) - 90.0


# ── Buying documents: a line with no cost must not value stock at nothing (re-review 1, S1) ───

def _stock_after(item):
    from apps.products.models.inventory_layer import InventoryLayer
    item.refresh_from_db()
    return [float((layer.cost or {}).get('landed') or 0) for layer in InventoryLayer.objects.filter(item_id=item.pk)], \
        float(item.cost.get('avg') or 0)


@pytest.mark.usefixtures('chart_of_accounts')
@pytest.mark.parametrize('sent, unit', [({}, 45.0), ({'cost': {'unit': 12}}, 12.0)], ids=['no cost', 'typed 12'])
@pytest.mark.parametrize('role', ['admin', 'agent'])
def test_a_receipt_line_sent_without_a_cost_makes_its_layer_and_the_average_at_the_items_cost(role, sent, unit, people, item, model_defaults):
    """Seen in the re-review: item cost 45, an agent's line with no cost, layer landed 0.00 and
    item.cost.avg rewritten to 0.00; an admin's the same."""
    from apps.products.models import Warehouse
    wh = Warehouse.objects.create(name='Fill WH', code='FILLWH')
    type(item).objects.filter(pk=item.pk).update(quantity={'on_hand': 0, 'on_po': 0, 'on_rc': 0, 'allocated': 0, 'available': 0})
    doc, line, _ = _saved_line(people[role], 'receipt', {'warehouse_id': wh.pk, **sent}, item)
    assert line.cost['unit'] == unit and float(line.totals['cost']) == 2 * unit
    layers, avg = _stock_after(item)
    assert layers == [unit] and avg == unit


@pytest.mark.usefixtures('chart_of_accounts')
@pytest.mark.parametrize('role', ['admin', 'agent'])
def test_a_purchase_line_sent_without_a_cost_is_received_at_the_items_cost(role, people, item, model_defaults):
    from apps.orgs.models import Vendor
    from apps.products.models import Warehouse
    from apps.transactions.services.convert.convert import convert_record
    Warehouse.objects.get_or_create(code='MAIN', defaults={'name': 'Main', 'is_active': True})
    type(item).objects.filter(pk=item.pk).update(quantity={'on_hand': 0, 'on_po': 0, 'on_rc': 0, 'allocated': 0, 'available': 0})
    vendor = Vendor.objects.create(company='Fill Vendor')
    doc, line, _ = _saved_line(people[role], 'purchase', {}, item, vendor_id=vendor.pk)
    assert line.cost['unit'] == 45.0 and float(line.totals['amount']) == 90.0
    convert_record(Actor(user=people[role], kind='user', source='wcapi'), 'purchase', doc.pk, 'receipt')
    layers, avg = _stock_after(item)
    assert layers == [45.0] and avg == 45.0


def _purchase_at(user, item, unit, level=1):
    """A purchase of the item at this unit cost, saved through the door: (purchase, its line)."""
    from apps.orgs.models import Vendor
    doc, line, _ = _saved_line(user, 'purchase', {'cost': {'unit': unit}}, item,
                               vendor_id=Vendor.objects.create(company=f'Named Vendor {unit}').pk)
    type(doc).objects.filter(pk=doc.pk).update(security_level=level)
    return doc, line


@pytest.mark.usefixtures('chart_of_accounts')
@pytest.mark.parametrize('sent, unit', [({}, 30.0), ({'cost': {'unit': 12}}, 12.0), ({'cost': {'unit': 0}}, 0.0)],
                         ids=['no cost', 'typed 12', 'typed 0'])
@pytest.mark.parametrize('role', ['admin', 'agent'])
def test_a_receipt_line_that_names_its_purchase_line_and_sends_no_cost_is_received_at_the_purchases_cost(
        role, sent, unit, people, item, model_defaults):
    """Final review 6: purchase line 30, item cost 45; the receipt line was stored at 45 and that
    became the layer. A typed cost stands, 0 included."""
    from apps.products.models import Warehouse
    wh = Warehouse.objects.create(name='Named WH', code='NAMEDWH')
    type(item).objects.filter(pk=item.pk).update(quantity={'on_hand': 0, 'on_po': 0, 'on_rc': 0, 'allocated': 0, 'available': 0})
    _purchase, bought = _purchase_at(people['admin'], item, 30)
    doc, line, _ = _saved_line(people[role], 'receipt', {
        'warehouse_id': wh.pk, 'refs': {'source': {'purchase_line_id': bought.pk}}, **sent}, item)
    assert line.cost['unit'] == unit
    layers, _avg = _stock_after(item)
    assert layers == [unit]


@pytest.mark.usefixtures('chart_of_accounts')
def test_a_purchase_line_of_another_item_or_one_the_caller_cannot_read_fills_at_the_items_cost(people, item, model_defaults):
    from apps.products.models import Warehouse
    from tests.conftest import ItemFactory
    wh = Warehouse.objects.create(name='Other WH', code='OTHERWH')
    other = ItemFactory()
    other.cost = {'standard': 7, 'last': 8}
    other.save()
    _doc, of_another_item = _purchase_at(people['admin'], other, 30)
    _doc, line, _ = _saved_line(people['admin'], 'receipt', {
        'warehouse_id': wh.pk, 'refs': {'source': {'purchase_line_id': of_another_item.pk}}}, item)
    assert line.cost['unit'] == 45.0                                   # not that line's 30
    _doc, above_them = _purchase_at(people['admin'], item, 31, level=5)   # above what an agent reads
    _doc, line, _ = _saved_line(people['agent'], 'receipt', {
        'warehouse_id': wh.pk, 'refs': {'source': {'purchase_line_id': above_them.pk}}}, item)
    assert line.cost['unit'] == 45.0                                   # a purchase they cannot open tells them nothing


@pytest.mark.parametrize('sent, unit, margin', [({}, 45.0, 110.0), ({'cost': {'unit': 12}}, 12.0, 176.0)], ids=['no cost', 'typed 12'])
def test_a_rep_who_sees_cost_sets_it_at_the_save_door_as_sales_does(sent, unit, margin, people, item, model_defaults):
    """The save-door tests above narrow the rep's item list first. Here it is '@all', as shipped (Q741), and a
    cost the rep types on a quote stands (Q742); a line sent without one gets the item's."""
    _grant('item', 'rep', {'view': ['@all']})
    _as_the_rule_leaves('quote', 'rep')
    assert pr.sees_cost_and_margin(Actor(user=people['rep'], kind='user', source='wcapi')) == (True, True)
    _, line, result = _saved_line(people['rep'], 'quote', {'price': {'unit': 100}, **sent}, item)
    assert line.cost['unit'] == unit and float(line.totals['margin']) == margin
    assert not any('Not saved: the cost' in str(m) for m in result.messages)
