"""An agent sets cost in operations; each cost it sets is in the record's cost.log until a person
clears it, and the admins are told by one standing Action (Q656, Q664, Q666).

Bill, 2026-12-25: "yes Alice can set costs, but should alert the user when she must. Users need
to fix their data." Q664: "yes and there should be a cost.log anomolies". Q666: "I think a running
log the users clear." The log is for operations. On quotes, orders and invoices an agent's typed
cost is kept as an employee's is (Q670: "Alice needs price and cost, she is like staff") and
is not logged: those documents hold no cost log.

Rewritten to the rulings from the per-record Action these tests first held (the w10 review, and
Q664 and Q666 after it): what was asserted of an Action's text is asserted of the log's entries.
"""
import pytest

from apps.core.models import Action, Contact
from apps.core.services import access, cost_log
from apps.core.services.door import Actor
from apps.core.services.new import new_record
from apps.core.services.save import save_record
from tests.utils import sign_in

pytestmark = pytest.mark.django_db


@pytest.fixture
def people():
    made = {role: Contact.objects.create(email=f'{role}@cost.fake', role=role, is_staff=True)
            for role in ('admin', 'agent', 'sales')}
    made['agent'].name_first, made['agent'].name_last = 'Alice', 'Agent'
    made['agent'].save()
    made['owner'] = Contact.objects.create(email='owner@cost.fake', role='admin', is_superuser=True, is_active=True)
    return made


@pytest.fixture
def item():
    from tests.conftest import ItemFactory
    it = ItemFactory()
    it.cost = {'standard': 40, 'last': 45}
    it.price = {'base': 100, 'retail': 100}
    it.security_level = 1                                    # an agent sees level 1 up
    it.save()
    it.refresh_from_db()
    return it


def _as(user):
    return Actor(user=user, kind='user', source='wcapi')


def _log(record, key='item'):
    record.refresh_from_db()
    return cost_log.log_of(key, {f.name: getattr(record, f.attname) for f in record._meta.concrete_fields})


def _standing():
    return Action.objects.filter(refs__has_key='cost_log').order_by('pk')


def _set(user, record, model, **payload):
    record.refresh_from_db()
    return save_record(_as(user), payload, model_key=model, record_id=record.pk, expected_version=record.version)


def test_an_agent_sets_an_items_cost_and_it_is_logged_on_the_item_with_old_new_who_and_when(people, item):
    import time
    before = int(time.time() * 1000)
    result = _set(people['agent'], item, 'item', cost={**item.cost, 'standard': 4.25})
    item.refresh_from_db()
    assert item.cost['standard'] == 4.25 and item.cost['last'] == 45              # set, and only what was sent
    entry, = item.cost['log']                                                     # branch.leaf cost.log
    assert (entry['path'], entry['old'], entry['new']) == ('cost.standard', 40, 4.25)
    assert entry['by'] == people['agent'].pk and entry['by_name'] == 'Alice Agent'
    assert before <= entry['dt'] <= int(time.time() * 1000)                       # UTC, epoch ms as every dt
    assert entry['why'] == 'set by an agent' and entry['times'] == 1
    assert any('cost log' in str(m) for m in result.messages)                     # and the agent is told so


def test_the_admins_are_told_by_one_standing_action_however_many_records_change(people, item):
    """A bulk load raises one Action, not one per record (25 items gave 25; the review, a)."""
    from tests.conftest import ItemFactory
    items = [item] + [ItemFactory(security_level=1) for _ in range(5)]
    for it in items:
        _set(people['agent'], it, 'item', cost={'standard': 3})
    action = _standing().get()
    assert [p['id'] for p in action.assigned_to] == [people['admin'].pk, people['owner'].pk]   # role admin and the superuser who is a person (Q664)          # the admins, as a hook fault's is
    assert action.priority == 3 and action.kanban_column == 'Backlog'
    said = action.description['en']
    assert '/wcapi/item/?cost__log__isnull=false' in said                         # how to list them
    assert '/wcapi/serial/?config__cost_log__isnull=false' in said
    assert not any(it.ida in said for it in items) and len(said) < 1500           # names no record, never grows


def test_the_standing_action_is_raised_again_after_it_was_completed_when_a_new_entry_arrives(people, item):
    _set(people['agent'], item, 'item', cost={'standard': 3})
    first = _standing().get()
    _set(people['agent'], item, 'item', cost={'standard': 4})
    assert list(_standing()) == [first]                                           # reused while open
    Action.objects.filter(pk=first.pk).update(kanban_column='Complete')
    _set(people['agent'], item, 'item', cost={'standard': 5})
    assert [a.kanban_column for a in _standing()] == ['Complete', 'Backlog']


@pytest.mark.parametrize('done', [{'status': 'canceled'}, {'status': 'complete'}, {'is_active': False}],
                         ids=['canceled', 'status complete', 'deactivated'])
def test_the_standing_action_is_raised_again_once_an_admin_has_canceled_it(done, people, item):
    """Final review 4: an admin set status canceled, the column stayed Backlog, and no Action was
    ever opened again: every later cost was told to no one."""
    _set(people['agent'], item, 'item', cost={'standard': 3})
    first = _standing().get()
    result = _set(people['admin'], first, 'action', **done)                      # the admin's own save
    first.refresh_from_db()
    assert first.kanban_column == 'Backlog' and result.obj_id == first.pk
    _set(people['agent'], item, 'item', cost={'standard': 5})
    second = _standing().exclude(pk=first.pk).get()                              # a new one, for the new entry
    assert second.kanban_column == 'Backlog' and second.status not in ('complete', 'canceled') and second.is_active
    _set(people['agent'], item, 'item', cost={'standard': 6})
    assert _standing().count() == 2                                              # and it is reused while it stands


def test_a_failing_hooks_action_is_raised_again_once_it_was_canceled(people, item):
    """The same test of open, in the one function (verbs.open_admin_actions)."""
    from apps.core.services import verbs
    from apps.core.services.behaviours import HookContext
    ctx = HookContext(actor=_as(people['admin']), verb='save', model_key='item', obj=item)
    faults = Action.objects.filter(refs__has_key='hook_fault')
    verbs._open_fault_action(ctx, 'item~save_post', 'code', 'it failed')
    verbs._open_fault_action(ctx, 'item~save_post', 'code', 'it failed')
    assert faults.count() == 1                                                    # one while it stands
    faults.update(status='canceled')
    verbs._open_fault_action(ctx, 'item~save_post', 'code', 'it failed')
    assert faults.count() == 2 and verbs.open_admin_actions(refs__has_key='hook_fault').count() == 1


def test_many_changes_to_one_item_all_save_and_the_log_stays_small_and_copies_no_history(people, item):
    """The first build printed the item's whole cost.history into one growing Action, and the
    eleventh change was refused for its size (the review, 1). The log never refuses a save."""
    import json
    from common.models import MAX_SAVE_FIELD_SIZE
    history = [{'dt': 1760000000000 + n, 'cost': n, 'source': 'receipt'} for n in range(60)]
    type(item).objects.filter(pk=item.pk).update(cost={**item.cost, 'history': history})
    for n in range(1, 201):
        item.refresh_from_db()
        _set(people['agent'], item, 'item',
             cost={**item.cost, 'standard': 40 + n, 'history': item.cost['history'] + [{'dt': n, 'cost': 40 + n}]})
    item.refresh_from_db()
    assert item.cost['standard'] == 240                                           # every one saved
    entry, = item.cost['log']                                                     # one figure, one uncleared entry
    assert (entry['path'], entry['old'], entry['new'], entry['times']) == ('cost.standard', 40, 240, 200)
    assert 'history' not in json.dumps(item.cost['log'])
    assert len(json.dumps(item.cost['log'])) < MAX_SAVE_FIELD_SIZE
    assert _standing().count() == 1


# Re-review 3: the cap folded the OLDEST entries away, so an agent pushed a real entry out with
# throwaway figures (and a 60-line work order lost its first 11), and a cost set back to where
# it started left "old 40, new 40" with the 0.01 it had been in between nowhere. These replace
# test_a_log_with_more_figures_than_it_holds_folds_the_oldest_and_counts_them.

def test_a_full_log_keeps_its_oldest_entries_and_counts_what_it_could_not_list(people, item):
    _set(people['agent'], item, 'item', cost={'standard': 0.01})
    _set(people['agent'], item, 'item', cost={'custom': {f'invented_{n}': n for n in range(1, 61)}})
    log = _log(item)
    assert log[0]['path'] == 'cost.standard' and (log[0]['old'], log[0]['new']) == (40, 0.01)   # still there
    assert len(log) == cost_log.MOST_ENTRIES + 1
    more = log[-1]
    assert more['path'] == cost_log.MORE and more['times'] == 11 and len(more['figures']) == cost_log.MOST_NAMED
    assert 'Check every cost on this record' in more['why']
    _set(people['agent'], item, 'item', cost={'standard': 0.02, 'last': 1})    # a held figure still updates; a new one is counted
    log = _log(item)
    assert (log[0]['new'], log[0]['times']) == (0.02, 2) and log[-1]['times'] == 12 and len(log) == cost_log.MOST_ENTRIES + 1
    assert "an entry named 'more'" in _standing().get().description['en']


def test_a_work_order_with_more_costed_lines_than_the_log_holds_keeps_its_first_lines(people, item, model_defaults):
    agent = _as(people['agent'])
    order = new_record(agent, 'workorder', {}).obj
    save_record(agent, {'id': order.pk, 'version': order.version, 'lines': [
        {'id': -n, '_dirty': True, 'item': {'item_id': item.pk}, 'quantity': {'active': 1}, 'cost': {'unit': 100 + n}}
        for n in range(1, 61)]}, model_key='workorder')
    log = _log(order, 'workorder')
    first = order.lines.order_by('line_number', 'pk').first()
    assert log[0]['path'] == f'line {first.line_number} cost.unit'
    assert len(log) == cost_log.MOST_ENTRIES + 1 and log[-1]['path'] == cost_log.MORE and log[-1]['times'] == 10


def test_a_cost_set_back_to_where_it_started_still_shows_what_it_was_set_to(people, item):
    _set(people['agent'], item, 'item', cost={'standard': 0.01})
    _set(people['agent'], item, 'item', cost={'standard': 40})
    entry, = _log(item)
    assert (entry['old'], entry['new'], entry['times']) == (40, 40, 2)
    assert (entry['low'], entry['high']) == (0.01, 40)


def test_the_records_with_uncleared_entries_are_an_ordinary_list_filter_on_the_leaf(client, people, item):
    """No report code: the list read, with its own check of who may choose rows by a cost."""
    from tests.conftest import ItemFactory
    other = ItemFactory(security_level=1)
    _set(people['agent'], item, 'item', cost={'standard': 3})
    sign_in(client, people['admin'])
    listed = client.get('/wcapi/item/?cost__log__isnull=false')
    assert listed.status_code == 200, listed.content
    ids = [row['id'] for row in listed.json()['data']['results']] if 'results' in listed.json().get('data', {}) \
        else [row['id'] for row in listed.json()['data']]
    assert ids == [item.pk] and other.pk not in ids
    from tests.test_line_level import _grant
    _grant('item', 'sales', {'view': ['ida', 'name'], 'edit': [], 'scope': {}})   # a role with no view of cost
    sign_in(client, people['sales'])
    refused = client.get('/wcapi/item/?cost__log__isnull=false')
    assert refused.status_code == 400 and refused.json()['error']['code'] == 'field_not_viewable'   # the list read's own refusal
    assert refused.json()['data'] is None


@pytest.mark.parametrize('role', ['admin', 'sales'])
def test_an_employee_setting_a_cost_logs_nothing_and_raises_nothing(people, item, role, grant_sales_items):
    _set(people[role], item, 'item', cost={**item.cost, 'standard': 4.25})
    item.refresh_from_db()
    assert item.cost['standard'] == 4.25 and 'log' not in item.cost and not _standing().exists()


@pytest.fixture
def grant_sales_items():
    from apps.core.models import Setting
    import json
    setting = Setting.objects.get(purpose='wc:model', parent_model='item')
    config = json.loads(json.dumps(setting.config))
    config['access']['roles']['sales'] = {'view': ['@all'], 'edit': ['@all'], 'scope': {}}
    Setting.objects.filter(pk=setting.pk).update(config=config)
    access.clear_cache()
    yield
    Setting.objects.filter(pk=setting.pk).update(config=setting.config)
    access.clear_cache()


def test_an_agent_saving_an_item_without_changing_a_cost_logs_nothing(people, item):
    _set(people['agent'], item, 'item', cost=dict(item.cost), purpose='restock')   # the form echoes cost whole
    assert _log(item) == [] and not _standing().exists()


def test_an_agent_sets_a_work_order_lines_cost_and_it_is_logged_on_the_work_order_with_the_line_named(people, item, model_defaults):
    agent = _as(people['agent'])
    order = new_record(agent, 'workorder', {}).obj
    save_record(agent, {'id': order.pk, 'version': order.version, 'lines': [
        {'id': -1, '_dirty': True, 'item': {'item_id': item.pk}, 'quantity': {'active': 2}}]}, model_key='workorder')
    line = order.lines.get()
    assert line.cost['unit'] == 45.0                         # the item's cost, set by the server: no one typed it
    assert _log(order, 'workorder') == [] and not _standing().exists()
    order.refresh_from_db()
    save_record(agent, {'id': order.pk, 'version': order.version, 'lines': [
        {'id': line.pk, '_dirty': True, 'cost': {'unit': 12}}]}, model_key='workorder')
    line.refresh_from_db()
    assert line.cost['unit'] == 12                           # was refused under the stricter reading
    entry, = _log(order, 'workorder')
    assert (entry['path'], entry['old'], entry['new']) == (f'line {line.line_number} cost.unit', 45.0, 12)


def test_a_cost_the_server_filled_is_not_said_to_be_the_agents(people, item, model_defaults):
    """A new line sent with no cost, or with an empty one, gets the item's cost from the server
    (for everyone): that figure is the server's, not the agent's, and is not logged."""
    agent = _as(people['agent'])
    for sent in ({}, {'cost': {'unit': None, 'freight': 0, 'handling': 0}}):
        order = new_record(agent, 'workorder', {}).obj
        save_record(agent, {'id': order.pk, 'version': order.version, 'lines': [
            {'id': -1, '_dirty': True, 'item': {'item_id': item.pk}, 'quantity': {'active': 2}, **sent}]},
            model_key='workorder')
        assert order.lines.get().cost['unit'] == 45.0
        assert _log(order, 'workorder') == [] and not _standing().exists()


def test_a_cost_an_agent_types_on_a_sell_line_is_kept_as_an_employees_is_and_nothing_is_logged(people, item, model_defaults):
    """Q670: an agent is as staff for cost, on documents too, so its typed cost on a sell line is
    kept as an employee's is (this test held Q628: dropped, with a message). The log is for
    operations: a quote, an order and an invoice hold none."""
    agent = _as(people['agent'])
    quote = new_record(agent, 'quote', {}).obj
    result = save_record(agent, {'id': quote.pk, 'version': quote.version, 'lines': [
        {'id': -1, '_dirty': True, 'item': {'item_id': item.pk}, 'quantity': {'active': 2},
         'price': {'unit': 100}, 'cost': {'unit': 12}}]}, model_key='quote')
    assert quote.lines.get().cost['unit'] == 12
    assert not any('Not saved: the cost' in str(m) for m in result.messages)
    quote.refresh_from_db()
    assert 'log' not in (quote.cost or {}) and not _standing().exists()
    assert 'quote' not in cost_log.LOG_AT and access.figures_held_from('agent', 'quote') == frozenset()


def test_an_agent_acting_as_an_employee_role_is_still_an_agent_setting_a_cost(people, item, grant_sales_items):
    actor = Actor(user=people['agent'], kind='user', source='wcapi', acting_as='sales')
    item.refresh_from_db()
    save_record(actor, {'cost': {'standard': 7}}, model_key='item', record_id=item.pk, expected_version=item.version)
    assert _log(item)[0]['acting_as'] == 'sales'


def test_an_agent_login_that_is_also_a_superuser_is_still_logged(people, item):
    """own_role answers superuser before it reads the contact's role, so such a login set cost
    and nobody was told (the review, 3). The log follows who the login is."""
    Contact.objects.filter(pk=people['agent'].pk).update(is_superuser=True)
    people['agent'].refresh_from_db()
    assert access.own_role(people['agent']) == 'superuser' and people['agent'].role == 'agent'
    _set(people['agent'], item, 'item', cost={'standard': 4.25})
    assert [(e['path'], e['old'], e['new']) for e in _log(item)] == [('cost.standard', 40, 4.25)]
    assert _standing().count() == 1


def test_a_failing_after_hook_still_opens_its_action_the_same_way(people):
    """The mechanism is shared, not copied: the hook fault's action comes from the same function."""
    from apps.core.services import verbs
    pk = verbs.open_admin_action(source='hook', title='Fix the user after hook at item.save.post',
                                 description='x', priority=4, refs={'hook_fault': {'key': 'k'}})
    action = Action.objects.get(pk=pk)
    assert action.priority == 4 and [p['id'] for p in action.assigned_to] == [people['admin'].pk, people['owner'].pk]   # role admin and the superuser who is a person (Q664)
    import inspect
    assert 'open_admin_action(' in inspect.getsource(verbs._open_fault_action)
    assert 'open_admin_action(' in inspect.getsource(cost_log._tell_admins)


def test_a_unit_an_agent_receives_with_a_cost_is_logged_too_and_one_with_none_is_not(people, item):
    """serial~stock sets the unit's cost itself, past the save payload: the same log. A serial's
    cost is config.cost, a number, so its log is config.cost_log."""
    from apps.products.models import Serial
    from apps.products.services.serial.serial_receive import receive_unit
    made = receive_unit(_as(people['agent']), item.pk, 'SN-COST-1', cost=19.5)
    unit = Serial.objects.get(pk=made['serial_id'])
    entry, = unit.config['cost_log']
    assert (entry['path'], entry['old'], entry['new'], entry['by_name']) == ('config.cost', 0.0, 19.5, 'Alice Agent')
    plain = Serial.objects.get(pk=receive_unit(_as(people['agent']), item.pk, 'SN-COST-2')['serial_id'])
    by_admin = Serial.objects.get(pk=receive_unit(_as(people['admin']), item.pk, 'SN-COST-3', cost=19.5)['serial_id'])
    assert 'cost_log' not in plain.config and 'cost_log' not in by_admin.config
    assert _standing().count() == 1


def test_each_model_an_agent_sets_cost_on_has_a_leaf_for_its_log_that_is_a_cost_to_the_roles():
    """The log is a leaf, so roles are given it by their lists, and a cost to every rule about
    cost: a role held from cost neither reads it nor chooses rows by it."""
    from apps.core.services.field_leaves import model_leaves
    for key, (field, leaf) in cost_log.LOG_AT.items():
        path = f'{field}.{leaf}'
        assert path in model_leaves(key)['leaves'], key
        assert access.figure_kind(path, key) == 'cost', key
        assert key in access.AGENT_COST_MODELS
    assert set(cost_log.LOG_AT) == access.AGENT_COST_MODELS - {'workorder_line', 'pending'}   # a line logs on its work order


# ── the standing Action is the admins' ────────────────────────────────────────────────────────
# The agent's role edits actions, so it could rewrite the Action that tells the admins, unassign
# it, complete it or deactivate it (the review, 2).

@pytest.fixture
def standing(people, item):
    _set(people['agent'], item, 'item', cost={**item.cost, 'standard': 4.25})
    return _standing().get()


@pytest.mark.parametrize('change', [
    {'description': {'en': 'Nothing to see.'}},
    {'assigned_to': []},
    {'kanban_column': 'Complete'},
    {'is_active': False},
], ids=['edit', 'unassign', 'complete', 'deactivate'])
def test_the_agent_may_not_change_or_close_the_standing_action(people, item, standing, change):
    from apps.core.services.door import Refused
    with pytest.raises(Refused) as refused:
        save_record(_as(people['agent']), change, model_key='action', record_id=standing.pk,
                    expected_version=standing.version)
    assert refused.value.status == 403 and refused.value.code == 'cost_log_action_is_the_admins'
    assert 'action~comment' in refused.value.message                 # coaches what it may do
    kept = Action.objects.get(pk=standing.pk)
    assert (kept.description, kept.assigned_to, kept.kanban_column, kept.is_active) == \
        (standing.description, standing.assigned_to, standing.kanban_column, standing.is_active)


def test_the_agent_may_not_delete_the_standing_action_nor_run_a_command_that_changes_it(people, standing):
    from apps.core.services.delete import delete_record
    from apps.core.services.door import Refused
    from apps.core.services.verbs import run_command
    from tests.test_line_level import _grant
    _grant('action', 'agent', {'view': ['@all'], 'edit': ['@all'], 'scope': {}, 'create': True, 'delete': True})
    for attempt in (lambda: delete_record(_as(people['agent']), 'action', standing.pk),
                    lambda: run_command(_as(people['agent']), 'clock_in', 'action', standing.pk, {})):
        with pytest.raises(Refused) as refused:
            attempt()
        assert refused.value.code == 'cost_log_action_is_the_admins'
    assert Action.objects.filter(pk=standing.pk).exists()


def test_the_agent_may_say_why_on_the_standing_action_and_an_admin_works_it_as_any_action(people, standing):
    from apps.core.services.verbs import run_command
    said = run_command(_as(people['agent']), 'comment', 'action', standing.pk, {'text': 'Vendor quote of today.'})
    assert said['entry']['mgs'] == 'Vendor quote of today.'
    standing.refresh_from_db()
    save_record(_as(people['admin']), {'kanban_column': 'Complete'}, model_key='action', record_id=standing.pk,
                expected_version=standing.version)
    assert Action.objects.get(pk=standing.pk).kanban_column == 'Complete'


def test_no_one_dresses_an_action_as_the_standing_one(people, item, standing):
    """With the mark, an action of the agent's own would stand in for the admins' and no new one
    would be raised. The mark is no leaf of the action, so the save door drops it."""
    mark = {'cost_log': {'standing': True}}
    for who in ('agent', 'admin'):
        made = save_record(_as(people[who]), {'action': {'en': 'x'}, 'refs': mark}, model_key='action').obj
        save_record(_as(people[who]), {'refs': mark, 'refs.cost_log': mark['cost_log']}, model_key='action',
                    record_id=made.pk, expected_version=Action.objects.get(pk=made.pk).version)
    assert list(_standing()) == [standing]


# ── the users clear the log; no one writes it ─────────────────────────────────────────────────
# Q666: "a running log the users clear." Clearing is a person's statement that the data is fixed.

@pytest.fixture
def logged(people, item):
    """An item with two uncleared entries."""
    _set(people['agent'], item, 'item', cost={'standard': 4.25, 'last': 4.5})
    assert [e['path'] for e in _log(item)] == ['cost.last', 'cost.standard']
    return item


@pytest.mark.parametrize('role', ['admin', 'sales'])
def test_a_person_whose_role_edits_cost_clears_entries_one_or_all(people, logged, role, grant_sales_items):
    last, standard = _log(logged)
    _set(people[role], logged, 'item', cost={'log': [standard]})                  # checked cost.last: clear it
    assert _log(logged) == [standard]
    _set(people[role], logged, 'item', cost={'log': []})
    logged.refresh_from_db()
    assert 'log' not in logged.cost                                               # no key: the list filter drops it
    assert (logged.cost['standard'], logged.cost['last']) == (4.25, 4.5)          # clearing changes no cost


def test_a_person_whose_role_does_not_edit_the_log_does_not_clear_it(people, logged):
    from tests.test_line_level import _grant
    _grant('item', 'sales', {'view': ['@all'], 'edit': ['name'], 'scope': {}})
    result = _set(people['sales'], logged, 'item', cost={'log': []}, name='Renamed')
    assert len(_log(logged)) == 2 and logged.name == 'Renamed'
    assert any('Not saved' in str(m) for m in result.messages)


def _agent_actors(people):
    """The agent login as itself, acting as an employee role, and ticked superuser (S2-017)."""
    flagged = Contact.objects.create(email='flagged@cost.fake', role='agent', is_staff=True, is_superuser=True)
    return {'agent': _as(people['agent']),
            'acting as sales': Actor(user=people['agent'], kind='user', source='wcapi', acting_as='sales'),
            'superuser flag': _as(flagged)}


@pytest.mark.parametrize('who', ['agent', 'acting as sales', 'superuser flag'])
@pytest.mark.parametrize('payload', [{'cost': {'log': []}}, {'cost.log': []}, {'cost': {'log': 'cleared'}}],
                         ids=['whole', 'dotted', 'not a list'])
def test_an_agent_login_clears_nothing_whatever_its_role_data_or_flags(people, logged, who, payload, grant_sales_items):
    from apps.core.services.door import Refused
    before = _log(logged)
    with pytest.raises(Refused) as refused:
        save_record(_agent_actors(people)[who], payload, model_key='item', record_id=logged.pk,
                    expected_version=logged.version)
    assert refused.value.status == 403 and refused.value.code == 'cost_log_cleared_by_people'
    assert 'as it is stored' in refused.value.message                             # coaches what to send
    assert _log(logged) == before


@pytest.mark.parametrize('who', ['agent', 'superuser flag', 'admin'])
def test_no_one_adds_or_edits_an_entry(people, logged, who):
    from apps.core.services.door import Refused
    actor = {**_agent_actors(people), 'admin': _as(people['admin'])}[who]
    last, standard = _log(logged)
    invented = {**standard, 'path': 'cost.avg', 'new': 1}
    for log in ([last, {**standard, 'new': 40}], [last, standard, invented], [invented]):
        with pytest.raises(Refused) as refused:
            save_record(actor, {'cost': {'log': log}}, model_key='item', record_id=logged.pk,
                        expected_version=logged.version)
        assert refused.value.code == 'cost_log_is_the_servers'
    assert _log(logged) == [last, standard]
    with pytest.raises(Refused) as refused:                                       # nor is a record born with one
        save_record(actor, {'name': 'New part', 'cost': {'log': [invented]}}, model_key='item')
    assert refused.value.code == 'cost_log_is_the_servers'


def test_an_agent_goes_on_saving_a_record_that_has_entries_and_the_form_may_echo_the_log(people, logged):
    logged.refresh_from_db()
    _set(people['agent'], logged, 'item', cost={**logged.cost, 'standard': 6}, purpose='restock')
    assert [(e['path'], e['old'], e['new'], e['times']) for e in _log(logged)] == \
        [('cost.last', 45, 4.5, 1), ('cost.standard', 40, 6, 2)]


def test_a_serials_log_is_held_the_same_way(people, item):
    from apps.core.services.door import Refused
    from apps.products.models import Serial
    from apps.products.services.serial.serial_receive import receive_unit
    unit = Serial.objects.get(pk=receive_unit(_as(people['agent']), item.pk, 'SN-COST-9', cost=19.5)['serial_id'])
    with pytest.raises(Refused) as refused:
        save_record(_as(people['agent']), {'config': {'cost_log': []}}, model_key='serial', record_id=unit.pk,
                    expected_version=unit.version)
    assert refused.value.code == 'cost_log_cleared_by_people'
    save_record(_as(people['admin']), {'config': {'cost_log': []}}, model_key='serial', record_id=unit.pk,
                expected_version=unit.version)
    unit.refresh_from_db()
    assert 'cost_log' not in unit.config and unit.config['cost'] == 19.5


# ── Re-review 2: the log is written from what was stored before against what is stored after ──
# The writer read the payload its own way and missed the door's operation form ({mode, value})
# and a line named by its uuid: the cost changed, no entry, no Action.

def _paths(record, key='item'):
    return {e['path']: (e['old'], e['new']) for e in _log(record, key)}


def test_a_cost_set_through_the_doors_operation_form_is_logged(people, item):
    _set(people['agent'], item, 'item', **{'cost.standard': {'mode': 'update', 'value': 7.5}})
    _set(people['agent'], item, 'item', **{'cost.last': {'mode': 'update', 'value': 8.5}})
    assert item.__class__.objects.get(pk=item.pk).cost['standard'] == 7.5
    assert _paths(item) == {'cost.standard': (40, 7.5), 'cost.last': (45, 8.5)}
    assert _standing().count() == 1


def test_a_cost_cleared_through_the_doors_delete_form_is_logged(people, item):
    _set(people['agent'], item, 'item', **{'cost.standard': {'mode': 'delete'}})
    assert not item.__class__.objects.get(pk=item.pk).cost.get('standard')
    assert _paths(item) == {'cost.standard': (40, None)}


def test_a_boms_snapshot_and_a_serials_cost_set_through_the_operation_form_are_logged(people, item):
    from apps.products.models import BillOfMaterial, Serial
    from apps.products.services.serial.serial_receive import receive_unit
    bom = BillOfMaterial.objects.create(parent_item=item, child_item=_other_item(), quantity=1, security_level=1)
    _set(people['agent'], bom, 'bill_of_material', cost_snapshot={'mode': 'update', 'value': 3.25})
    assert [(e['path'], e['new']) for e in _log(bom, 'bill_of_material')] == [('cost_snapshot', 3.25)]
    unit = Serial.objects.get(pk=receive_unit(_as(people['admin']), item.pk, 'SN-COST-OP', cost=19.5)['serial_id'])
    assert _log(unit, 'serial') == []                        # an employee received it
    _set(people['agent'], unit, 'serial', **{'config.cost': {'mode': 'update', 'value': 2}})
    assert [(e['path'], e['old'], e['new']) for e in _log(unit, 'serial')] == [('config.cost', 19.5, 2)]


def _other_item():
    from tests.conftest import ItemFactory
    other = ItemFactory()
    type(other).objects.filter(pk=other.pk).update(security_level=1)
    return other


def test_a_saved_work_order_lines_cost_set_with_the_line_named_by_uuid_is_logged(people, item, model_defaults):
    admin, agent = _as(people['admin']), _as(people['agent'])
    order = new_record(admin, 'workorder', {}).obj
    save_record(admin, {'id': order.pk, 'version': order.version, 'lines': [
        {'id': -1, '_dirty': True, 'item': {'item_id': item.pk}, 'quantity': {'active': 2}}]}, model_key='workorder')
    line = order.lines.get()
    assert _log(order, 'workorder') == []
    order.refresh_from_db()
    save_record(agent, {'id': order.pk, 'version': order.version, 'lines': [
        {'uuid': str(line.uuid), '_dirty': True, 'cost': {'unit': 3}}]}, model_key='workorder')
    line.refresh_from_db()
    assert line.cost['unit'] == 3
    assert _paths(order, 'workorder') == {f'line {line.line_number} cost.unit': (45.0, 3)}


def test_what_the_server_works_out_from_an_agents_figure_is_not_a_second_entry(people, item, model_defaults):
    """Totals, sums of lines and the like follow the figure the agent set: one entry, the figure's."""
    agent = _as(people['agent'])
    order = new_record(agent, 'workorder', {}).obj
    save_record(agent, {'id': order.pk, 'version': order.version, 'lines': [
        {'id': -1, '_dirty': True, 'item': {'item_id': item.pk}, 'quantity': {'active': 2}, 'cost': {'unit': 12}}]},
        model_key='workorder')
    line = order.lines.get()
    assert _paths(order, 'workorder') == {f'line {line.line_number} cost.unit': (None, 12)}


# ── Re-review 4: every model that holds a log takes its record back as stored, and its clear ──
# A BOM's config was checked against the base schema, which has no cost_log: with a log on it,
# any save carrying config answered 400 envelope_invalid, the user's plain clear included.

ENTRY = {'dt': 1, 'path': 'x', 'old': 1, 'new': 2, 'by': 0, 'by_name': 'an agent', 'times': 1, 'why': 'set by an agent'}


def _with_a_log(key, admin, item):
    """A record of each model that holds a log, with one entry on it as the server writes it."""
    from apps.products.models import BillOfMaterial, Serial, Warehouse
    from apps.products.models.inventory_layer import InventoryLayer
    if key == 'item':
        record = item
    elif key == 'bill_of_material':
        record = BillOfMaterial.objects.create(parent_item=item, child_item=_other_item(), quantity=1)
    elif key == 'serial':
        record = Serial.objects.create(item_id=item.pk, serial_ida='SN-LOG-1')
    elif key == 'workorder':
        record = new_record(admin, 'workorder', {}).obj
    else:
        wh = Warehouse.objects.create(name='Log WH', code='LOGWH')
        record = InventoryLayer.objects.create(item=item, warehouse=wh)
    field, leaf = cost_log.LOG_AT[key]
    record.refresh_from_db()
    type(record).objects.filter(pk=record.pk).update(**{field: {**(getattr(record, field) or {}), leaf: [dict(ENTRY)]}})
    record.refresh_from_db()
    return record, field, leaf


@pytest.mark.parametrize('how', ['echo', 'whole clear', 'dotted clear'])
@pytest.mark.parametrize('key', sorted(cost_log.LOG_AT))
def test_a_record_with_a_log_saves_back_as_stored_and_a_person_clears_it_either_way(key, how, people, item, model_defaults):
    admin = _as(people['admin'])
    record, field, leaf = _with_a_log(key, admin, item)
    held = getattr(record, field)
    payload = {'echo': {field: held}, 'whole clear': {field: {**held, leaf: []}}, 'dotted clear': {f'{field}.{leaf}': []}}[how]
    save_record(admin, payload, model_key=key, record_id=record.pk, expected_version=record.version)
    assert _log(record, key) == ([ENTRY] if how == 'echo' else [])
    assert how == 'echo' or leaf not in getattr(record, field)


# ── Re-review 5: the Action goes to the admins who are people (Q664) ──────────────────────────
# It went to active superusers only: with admins of role admin and no superuser it was assigned
# to no one, and an agent login ticked superuser was itself an assignee.

def _assignees():
    return [int(a['id']) for a in (_standing().get().assigned_to or [])]


def test_the_action_goes_to_role_admin_and_to_superusers_who_are_people_never_to_an_agent(people, item):
    Contact.objects.filter(pk=people['agent'].pk).update(is_superuser=True)        # an older install's agent
    retired = Contact.objects.create(email='gone@cost.fake', role='admin', is_active=False)
    other = Contact.objects.create(email='root@cost.fake', role='sales', is_superuser=True, is_active=True)
    _set(people['agent'], item, 'item', cost={'standard': 41})
    assert sorted(_assignees()) == sorted([people['admin'].pk, people['owner'].pk, other.pk])
    assert people['agent'].pk not in _assignees() and retired.pk not in _assignees()


def test_with_no_admin_to_tell_the_action_is_still_opened_and_the_log_says_no_one_has_it(people, item):
    from apps.core.models.log import Log
    Contact.objects.exclude(pk=people['agent'].pk).update(role='sales', is_superuser=False)
    Contact.objects.filter(pk=people['agent'].pk).update(is_superuser=True)
    _set(people['agent'], item, 'item', cost={'standard': 41})
    action = _standing().get()                                # not dropped
    assert not action.assigned_to
    row = Log.objects.get(purpose='audit', action='no_admin_to_tell')
    assert row.record_id == action.pk and 'no one' in row.config['name']
    assert _log(item)[0]['new'] == 41                          # and the cost is still in the record's log


# ── Re-review 7: a clone starts with an empty log ─────────────────────────────────────────────
# The clone copied cost.log, and the save door refused the copy as an invented entry, to an
# admin as well. (Behind it: cloning a work order with lines failed for anyone, the reprice
# hook reading a price a work order line has not.)

def _agents_work_order(people, item):
    agent = _as(people['agent'])
    order = new_record(agent, 'workorder', {}).obj
    save_record(agent, {'id': order.pk, 'version': order.version, 'lines': [
        {'id': -1, '_dirty': True, 'item': {'item_id': item.pk}, 'quantity': {'active': 2}, 'cost': {'unit': 12}}]},
        model_key='workorder')
    assert len(_log(order, 'workorder')) == 1
    return order


@pytest.mark.parametrize('who', ['admin', 'agent'])
def test_a_work_order_with_an_uncleared_log_is_cloned_and_the_copy_has_no_log(who, people, item, model_defaults):
    from apps.core.services.record_clone import clone
    order = _agents_work_order(people, item)
    Action.objects.filter(refs__has_key='cost_log').update(kanban_column='Complete')
    copy = type(order).objects.get(pk=clone(_as(people[who]), 'workorder', order)['clone_id'])
    from apps.products.services.price_resolver import resolve_cost
    # The item's cost today, as a line entered today gets (Bill, 2026-12-30, Q885), not the source line's 12.
    assert copy.lines.get().cost['unit'] == float(resolve_cost(item).unit) != 12
    assert _log(copy, 'workorder') == []                             # not the source's entries, and no new one:
    assert not _standing().exclude(kanban_column='Complete').exists()   # a copy's costs are not the cloner's figures
    assert len(_log(order, 'workorder')) == 1                        # the source keeps its own


def test_an_item_with_an_uncleared_log_is_cloned_without_it(people, item):
    from apps.core.services.record_clone import clone
    _set(people['agent'], item, 'item', cost={'standard': 41})
    item.refresh_from_db()
    copy = type(item).objects.get(pk=clone(_as(people['admin']), 'item', item)['clone_id'])
    assert copy.cost['standard'] == 41 and _log(copy) == []


def test_a_connection_does_not_clear_the_log_whatever_its_role_edits(people, item):
    """Final review f: the hold refused only an agent login. Q666: the users clear it."""
    import copy
    from types import SimpleNamespace
    from apps.core.services.door import Refused
    _set(people['agent'], item, 'item', cost={'standard': 3})
    item.refresh_from_db()
    stored = {'cost': copy.deepcopy(item.cost)}
    item.cost = {k: v for k, v in item.cost.items() if k != 'log'}             # what its save would leave
    connection = Actor.for_connection(SimpleNamespace(pk=1))
    with pytest.raises(Refused) as refused:
        cost_log.hold(connection, 'item', item, stored)
    assert refused.value.code == 'cost_log_cleared_by_people' and 'connection' in refused.value.message
    cost_log.hold(_as(people['admin']), 'item', item, stored)                  # a person clears it
    assert 'log' not in item.cost
