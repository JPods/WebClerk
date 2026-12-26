"""An agent sets cost in operations, and the admins are told each time (Q656).

Bill, 2026-12-25: "yes Alice can set costs, but should alert the user when she must. Users need
to fix their data." The alert is an Action for the admins, opened the way a failing after hook's
is (verbs.open_admin_action): it names the record, each cost with its old and new value, and who
set it. Quotes, orders and invoices do not change: a cost typed on a sell line is still dropped
(Q628), so there is nothing to tell.
"""
import pytest

from apps.core.models import Action, Contact
from apps.core.services import access
from apps.core.services.door import Actor
from apps.core.services.new import new_record
from apps.core.services.save import save_record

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


def _alerts(model=None, record_id=None):
    found = Action.objects.filter(refs__has_key='cost_alert')
    if model:
        found = found.filter(refs__cost_alert__model=model, refs__cost_alert__record_id=record_id)
    return found.order_by('pk')


def _set(user, record, model, **payload):
    record.refresh_from_db()
    return save_record(_as(user), payload, model_key=model, record_id=record.pk, expected_version=record.version)


def test_an_agent_sets_an_items_cost_and_the_admins_are_told_what_changed_and_who(people, item):
    result = _set(people['agent'], item, 'item', cost={**item.cost, 'standard': 4.25})
    item.refresh_from_db()
    assert item.cost['standard'] == 4.25 and item.cost['last'] == 45              # set, and only what was sent
    alert = _alerts('item', item.pk).get()
    said = alert.description['en']
    assert f'item {item.ida}' in said and f'#{item.pk}' in said                   # the record
    assert 'cost.standard: 40 → 4.25' in said                                     # old and new
    assert 'cost.last' not in said                                                # what did not change is not listed
    assert 'Alice Agent' in said and f'agent login #{people["agent"].pk}' in said  # who
    assert alert.priority == 3 and alert.kanban_column == 'Backlog'
    assert [p['id'] for p in alert.assigned_to] == [people['owner'].pk]           # the admins, as a hook fault's is
    assert alert.refs['links']['item'] == [{'id': item.pk}] or item.pk in str(alert.refs['links'])
    assert any('admins' in str(m) and str(alert.pk) in str(m) for m in result.messages)   # and the agent is told so


def test_a_second_change_is_added_to_the_open_action_and_a_completed_one_starts_another(people, item):
    _set(people['agent'], item, 'item', cost={**item.cost, 'standard': 4.25})
    _set(people['agent'], item, 'item', cost={'standard': 5})
    alert = _alerts('item', item.pk).get()                                        # still one
    assert 'cost.standard: 40 → 4.25' in alert.description['en']
    assert 'cost.standard: 4.25 → 5' in alert.description['en']
    Action.objects.filter(pk=alert.pk).update(kanban_column='Complete')
    _set(people['agent'], item, 'item', cost={'standard': 6})
    assert _alerts('item', item.pk).count() == 2


@pytest.mark.parametrize('role', ['admin', 'sales'])
def test_an_employee_setting_a_cost_raises_nothing(people, item, role, grant_sales_items):
    _set(people[role], item, 'item', cost={**item.cost, 'standard': 4.25})
    item.refresh_from_db()
    assert item.cost['standard'] == 4.25 and not _alerts().exists()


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


def test_an_agent_saving_an_item_without_changing_a_cost_raises_nothing(people, item):
    _set(people['agent'], item, 'item', cost=dict(item.cost), purpose='restock')   # the form echoes cost whole
    assert not _alerts().exists()


def test_an_agent_sets_a_work_order_lines_cost_and_the_line_is_named(people, item, model_defaults):
    agent = _as(people['agent'])
    order = new_record(agent, 'workorder', {}).obj
    save_record(agent, {'id': order.pk, 'version': order.version, 'lines': [
        {'id': -1, '_dirty': True, 'item': {'item_id': item.pk}, 'quantity': {'active': 2}}]}, model_key='workorder')
    line = order.lines.get()
    assert line.cost['unit'] == 45.0                         # the item's cost, set by the server: no one typed it
    assert not _alerts().exists()
    order.refresh_from_db()
    save_record(agent, {'id': order.pk, 'version': order.version, 'lines': [
        {'id': line.pk, '_dirty': True, 'cost': {'unit': 12}}]}, model_key='workorder')
    line.refresh_from_db()
    assert line.cost['unit'] == 12                           # was refused under the stricter reading
    said = _alerts('workorder', order.pk).get().description['en']
    assert f'line {line.line_number} cost.unit: 45.0 → 12' in said and f'workorder {order.ida}' in said


def test_a_cost_an_agent_types_on_a_sell_line_is_still_dropped_and_nothing_is_raised(people, item, model_defaults):
    """Q628 stands on quotes, orders and invoices: the agent's lists name no cost there."""
    agent = _as(people['agent'])
    quote = new_record(agent, 'quote', {}).obj
    result = save_record(agent, {'id': quote.pk, 'version': quote.version, 'lines': [
        {'id': -1, '_dirty': True, 'item': {'item_id': item.pk}, 'quantity': {'active': 2},
         'price': {'unit': 100}, 'cost': {'unit': 12}}]}, model_key='quote')
    assert quote.lines.get().cost['unit'] == 45.0
    assert any('Not saved: the cost' in str(m) for m in result.messages)
    assert not _alerts().exists()
    assert access.figures_held_from('agent', 'quote') == {'cost', 'margin'}


def test_an_agent_acting_as_an_employee_role_is_still_an_agent_setting_a_cost(people, item, grant_sales_items):
    actor = Actor(user=people['agent'], kind='user', source='wcapi', acting_as='sales')
    item.refresh_from_db()
    save_record(actor, {'cost': {'standard': 7}}, model_key='item', record_id=item.pk, expected_version=item.version)
    assert 'acting as sales' in _alerts('item', item.pk).get().description['en']


def test_a_failing_after_hook_still_opens_its_action_the_same_way(people):
    """The mechanism is shared, not copied: the hook fault's action comes from the same function."""
    from apps.core.services import verbs
    pk = verbs.open_admin_action(source='hook', title='Fix the user after hook at item.save.post',
                                 description='x', priority=4, refs={'hook_fault': {'key': 'k'}})
    action = Action.objects.get(pk=pk)
    assert action.priority == 4 and [p['id'] for p in action.assigned_to] == [people['owner'].pk]
    import inspect
    assert 'open_admin_action(' in inspect.getsource(verbs._open_fault_action)


def test_a_unit_an_agent_receives_with_a_cost_is_told_too_and_one_with_none_is_not(people, item):
    """serial~stock sets the unit's cost itself, past the save payload: the same action is opened."""
    from apps.products.models import Serial
    from apps.products.services.serial.serial_receive import receive_unit
    made = receive_unit(_as(people['agent']), item.pk, 'SN-COST-1', cost=19.5)
    unit = Serial.objects.get(pk=made['serial_id'])
    said = _alerts('serial', unit.pk).get().description['en']
    assert 'config.cost: 0.0 → 19.5' in said and 'Alice Agent' in said
    plain = receive_unit(_as(people['agent']), item.pk, 'SN-COST-2')
    assert not _alerts('serial', plain['serial_id']).exists()
    by_admin = receive_unit(_as(people['admin']), item.pk, 'SN-COST-3', cost=19.5)
    assert not _alerts('serial', by_admin['serial_id']).exists()


# ── the review of fix/w10 (critic/fix-w10-diff.md) ────────────────────────────────────────────

def test_an_agent_login_that_is_also_a_superuser_still_raises_the_alert(people, item):
    """own_role answers superuser before it reads the contact's role, so such a login set cost
    and nobody was told (review change 3). The alert follows who the login is."""
    Contact.objects.filter(pk=people['agent'].pk).update(is_superuser=True)
    people['agent'].refresh_from_db()
    assert access.own_role(people['agent']) == 'superuser' and people['agent'].role == 'agent'
    _set(people['agent'], item, 'item', cost={'standard': 4.25})
    item.refresh_from_db()
    assert item.cost['standard'] == 4.25
    assert 'cost.standard: 40 → 4.25' in _alerts('item', item.pk).get().description['en']


def test_many_cost_changes_on_one_item_all_save_and_no_alert_copies_the_cost_history(people, item):
    """The item's own cost.history lies under cost, so it was printed whole, before and after,
    into one action: the eleventh change was refused for the size of a description the agent
    never sent (review change 1)."""
    from common.models import MAX_SAVE_FIELD_SIZE
    history = [{'dt': 1760000000000 + n, 'cost': n, 'source': 'receipt'} for n in range(60)]
    type(item).objects.filter(pk=item.pk).update(cost={**item.cost, 'history': history})
    for n in range(1, 201):
        item.refresh_from_db()
        _set(people['agent'], item, 'item',
             cost={**item.cost, 'standard': 40 + n, 'history': item.cost['history'] + [{'dt': n, 'cost': 40 + n}]})
    item.refresh_from_db()
    assert item.cost['standard'] == 240                          # every one saved
    alerts = list(_alerts('item', item.pk))
    assert len(alerts) > 1                                        # a full action takes no more: a new one opens
    text = '\n'.join(a.description['en'] for a in alerts)
    assert 'history' not in text
    assert all(f'cost.standard: {39 + n} → {40 + n}' in text for n in (1, 11, 100, 200))   # none lost
    assert all(len(a.description['en'].encode()) < MAX_SAVE_FIELD_SIZE for a in alerts)


def test_an_alert_entry_is_this_change_alone_with_its_time_in_utc(people, item):
    import re
    _set(people['agent'], item, 'item', cost={**item.cost, 'standard': 4.25})
    said = _alerts('item', item.pk).get().description['en']
    entry = said.split('\n\n')[-1].splitlines()
    assert re.match(r'^\d{4}-\d{2}-\d{2} \d{2}:\d{2} UTC: Alice Agent \(agent login #\d+\) set cost on item ', entry[0])
    assert entry[1:] == ['  cost.standard: 40 → 4.25']


def test_a_cost_the_server_filled_or_left_at_nothing_is_not_said_to_be_the_agents(people, item, model_defaults):
    """A new work order line sent with an empty cost is priced by the server; nothing → 0 is no change."""
    agent = _as(people['agent'])
    order = new_record(agent, 'workorder', {}).obj
    save_record(agent, {'id': order.pk, 'version': order.version, 'lines': [
        {'id': -1, '_dirty': True, 'item': {'item_id': item.pk}, 'quantity': {'active': 2},
         'cost': {'unit': None, 'freight': 0, 'handling': 0}}]}, model_key='workorder')
    assert order.lines.get().cost['unit'] == 45.0
    assert not _alerts().exists()


@pytest.mark.parametrize('state', [{'kanban_column': 'Complete'}, {'is_active': False}, {'assigned_to': []}])
def test_an_alert_no_longer_in_front_of_anyone_takes_no_more_and_refuses_nothing(people, item, state):
    """Whatever state the record's alert is left in, the next change saves and is seen."""
    _set(people['agent'], item, 'item', cost={**item.cost, 'standard': 4.25})
    first = _alerts('item', item.pk).get()
    Action.objects.filter(pk=first.pk).update(**state)
    _set(people['agent'], item, 'item', cost={'standard': 5})
    item.refresh_from_db()
    assert item.cost['standard'] == 5
    second = _alerts('item', item.pk).exclude(pk=first.pk).get()
    assert 'cost.standard: 4.25 → 5' in second.description['en']
    assert second.is_active and second.kanban_column == 'Backlog' and second.assigned_to


# The agent could edit its own alert: rewrite it, unassign it, complete it or deactivate it, and
# later changes then went to an action nobody was looking at (review change 2).

@pytest.fixture
def alert(people, item):
    _set(people['agent'], item, 'item', cost={**item.cost, 'standard': 4.25})
    return _alerts('item', item.pk).get()


@pytest.mark.parametrize('change', [
    {'description': {'en': 'Nothing to see.'}},
    {'assigned_to': []},
    {'kanban_column': 'Complete'},
    {'is_active': False},
], ids=['edit', 'unassign', 'complete', 'deactivate'])
def test_the_agent_may_not_change_or_close_the_alert_of_its_own_cost(people, item, alert, change):
    from apps.core.services.door import Refused
    with pytest.raises(Refused) as refused:
        save_record(_as(people['agent']), change, model_key='action', record_id=alert.pk,
                    expected_version=alert.version)
    assert refused.value.status == 403 and refused.value.code == 'cost_alert_is_the_admins'
    assert 'action~comment' in refused.value.message                 # coaches what it may do
    kept = Action.objects.get(pk=alert.pk)
    assert (kept.description, kept.assigned_to, kept.kanban_column, kept.is_active) == \
        (alert.description, alert.assigned_to, alert.kanban_column, alert.is_active)
    _set(people['agent'], item, 'item', cost={'standard': 5})        # and the next change is seen there
    assert 'cost.standard: 4.25 → 5' in Action.objects.get(pk=alert.pk).description['en']


def test_the_agent_may_not_delete_its_alert_nor_run_a_command_that_changes_it(people, alert):
    from apps.core.services.delete import delete_record
    from apps.core.services.door import Refused
    from apps.core.services.verbs import run_command
    from tests.test_line_level import _grant
    _grant('action', 'agent', {'view': ['@all'], 'edit': ['@all'], 'scope': {}, 'create': True, 'delete': True})
    for attempt in (lambda: delete_record(_as(people['agent']), 'action', alert.pk),
                    lambda: run_command(_as(people['agent']), 'clock_in', 'action', alert.pk, {})):
        with pytest.raises(Refused) as refused:
            attempt()
        assert refused.value.code == 'cost_alert_is_the_admins'
    assert Action.objects.filter(pk=alert.pk).exists()


def test_the_agent_may_say_why_on_its_alert_and_an_admin_works_it_as_any_action(people, alert):
    from apps.core.services.verbs import run_command
    said = run_command(_as(people['agent']), 'comment', 'action', alert.pk, {'text': 'Vendor quote of today.'})
    assert said['entry']['mgs'] == 'Vendor quote of today.'
    alert.refresh_from_db()
    save_record(_as(people['admin']), {'kanban_column': 'Complete'}, model_key='action', record_id=alert.pk,
                expected_version=alert.version)
    assert Action.objects.get(pk=alert.pk).kanban_column == 'Complete'


def test_no_one_dresses_an_action_as_a_records_cost_alert(people, item, alert):
    """With the mark, an action of the agent's own would take the changes meant for the admins.
    The mark is no leaf of the action, so the save door drops it (this held before the review; the
    test keeps it so)."""
    mark = {'cost_alert': {'model': 'item', 'record_id': item.pk}}
    for who in ('agent', 'admin'):
        made = save_record(_as(people[who]), {'action': {'en': 'x'}, 'refs': mark}, model_key='action').obj
        save_record(_as(people[who]), {'refs': mark, 'refs.cost_alert': mark['cost_alert']}, model_key='action',
                    record_id=made.pk, expected_version=Action.objects.get(pk=made.pk).version)
    assert list(_alerts()) == [alert]
    _set(people['agent'], item, 'item', cost={'standard': 5})
    assert 'cost.standard: 4.25 → 5' in Action.objects.get(pk=alert.pk).description['en']
