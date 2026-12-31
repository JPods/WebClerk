"""A cost changed by hand stands, and leaves a process comment on the item and an audit Log (Bill, 2026-12-31).

Q908: "I think the users will have a justification for by hand changes. We can add a comments.process. Should we add
a log record also so it is easier to audit such changes." Q909: "yes and put it in this version we already have
app.core.log model".

By hand: a login saves the item with another cost figure on it, or completes an inventory adjustment that names a new
cost. Not by hand, and nothing is written: a receipt, a receipt that ends, the recalculation of the average, products
0036, a save by our own code, a clone's copy. The reason is asked for and never required.
"""
import pytest

from apps.core.models import Log
from apps.core.services import cost_by_hand
from apps.core.services.balance_checker import check_balances
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.core.services.verbs import run_command
from apps.products.models import Item
from tests.command_roles import login, shipped_access  # noqa: F401
from tests.test_a_receipt_moves_the_items_last_cost import _cost, _end, _sell, _typed_before
from tests.test_agent_cost_log import _as, _log, _set, item, people  # noqa: F401
from tests.test_deficit_fill import _complete_vendor, _receive
from tests.test_inventory_adjustment import _posted_stock, adjustment, clean

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]


def _rows(record=None):
    rows = Log.objects.filter(purpose='audit', action=cost_by_hand.ACTION).order_by('pk')
    return list(rows.filter(model_name='item', record_id=record.pk) if record is not None else rows)


def _notes(record):
    """The item's process comments that say a cost was changed by hand, as stored."""
    process = (Item.objects.get(pk=record.pk).comments or {}).get('process') or []
    return [entry for entry in process if entry.get('source') == cost_by_hand.ACTION]


def _nothing(*records):
    assert _rows() == []
    for record in records:
        assert _notes(record) == []


# ── typed on the item ───────────────────────────────────────────────────

def test_a_last_cost_typed_on_the_item_leaves_one_comment_and_one_log_row_with_old_new_who_and_why(people, item):
    saved = _set(people['admin'], item, 'item', cost={**item.cost, 'last': 51.5}, _reason='  the vendor\'s new\nprice list ')
    assert _cost(item)['last'] == 51.5                                  # the change stands
    [note] = _notes(item)
    assert note['mgs'] == ("Cost changed by hand (typed on the item): cost.last 45 → 51.5. "
                           "Reason: the vendor's new price list")
    assert note['user_id'] == people['admin'].pk and note['user'] and note['time']    # stamped as any process comment
    [row] = _rows(item)
    assert (row.model_name, row.record_id, row.user_id) == ('item', item.pk, people['admin'].pk)
    assert row.dt_created > 0
    [said] = row.comments['process']                                   # the row says it in words, stamped the same
    assert (said['mgs'], said['user_id'], said['source']) == (note['mgs'], people['admin'].pk, cost_by_hand.ACTION)
    assert row.config == {
        'changes': {'cost.last': {'old': 45, 'new': 51.5}},
        'details': {'ida': Item.objects.get(pk=item.pk).ida, 'how': 'typed on the item',
                    'reason': "the vendor's new price list", 'by_agent': False}}
    # The answer to the save is the record as stored: the form holds the comment without a reload.
    assert [e['mgs'] for e in saved.record['comments']['process'] if e.get('source') == cost_by_hand.ACTION] == [note['mgs']]
    assert '_reason' not in saved.record and not hasattr(Item.objects.get(pk=item.pk), '_reason')


def test_no_reason_is_no_refusal_and_the_comment_says_none_was_given(people, item):
    _set(people['admin'], item, 'item', cost={**item.cost, 'last': 46})
    [note] = _notes(item)
    assert note['mgs'] == 'Cost changed by hand (typed on the item): cost.last 45 → 46. No reason was given.'
    [row] = _rows(item)
    assert row.config['details']['reason'] == '' and row.config['changes'] == {'cost.last': {'old': 45, 'new': 46}}


def test_every_cost_figure_a_person_types_counts_and_one_save_is_one_comment_and_one_row(people, item):
    _set(people['admin'], item, 'item', _reason='annual review',
         cost={**item.cost, 'standard': 41.25, 'landed': 47, 'components': {'freight': 1.5}})
    [note] = _notes(item)
    assert note['mgs'] == ('Cost changed by hand (typed on the item): cost.components.freight nothing → 1.5, '
                           'cost.landed nothing → 47, cost.standard 40 → 41.25. Reason: annual review')
    [row] = _rows(item)
    assert row.config['changes'] == {'cost.components.freight': {'old': None, 'new': 1.5},
                                     'cost.landed': {'old': None, 'new': 47},
                                     'cost.standard': {'old': 40, 'new': 41.25}}


def test_a_save_that_changes_no_cost_figure_writes_nothing_though_it_gives_a_reason(people, item):
    # The form sends cost whole, and a figure may come back as text: 45 and "45.0" are one figure.
    _set(people['admin'], item, 'item', name='Renamed', cost={**item.cost, 'last': '45.0', 'currency': 'CAD'},
         price={'base': 120}, _reason='not about a cost')
    assert Item.objects.get(pk=item.pk).name == 'Renamed'
    _nothing(item)


def test_a_second_change_is_a_second_comment_and_a_second_row(people, item):
    _set(people['admin'], item, 'item', cost={**item.cost, 'last': 46})
    item.refresh_from_db()
    _set(people['owner'], item, 'item', cost={**item.cost, 'last': 47}, _reason='typo')
    assert [n['mgs'].split(': ', 1)[1] for n in _notes(item)] == ['cost.last 45 → 46. No reason was given.',
                                                                 'cost.last 46 → 47. Reason: typo']
    assert [r.user_id for r in _rows(item)] == [people['admin'].pk, people['owner'].pk]


def test_the_reason_is_words_and_nothing_else(people, item):
    with pytest.raises(Exception) as refused:
        _set(people['admin'], item, 'item', cost={**item.cost, 'last': 46}, _reason=['a', 'list'])
    assert '_reason' in str(refused.value)
    assert _cost(item)['last'] == 45
    _nothing(item)


# ── written together or not at all ──────────────────────────────────────

def test_a_refused_save_writes_neither(people, item):
    with pytest.raises(Refused) as refused:                             # the average is not typed: the whole save is refused
        _set(people['admin'], item, 'item', cost={**item.cost, 'last': 46, 'avg': 9}, _reason='x')
    assert refused.value.code == 'stock_changes_with_movements'
    assert _cost(item)['last'] == 45
    _nothing(item)


def test_a_log_that_cannot_be_written_takes_the_change_back(people, item, monkeypatch):
    def fails(*args, **kwargs):
        raise RuntimeError('the log is down')
    monkeypatch.setattr(Log, 'write', classmethod(fails))
    with pytest.raises(RuntimeError):
        _set(people['admin'], item, 'item', cost={**item.cost, 'last': 46})
    monkeypatch.undo()
    assert _cost(item)['last'] == 45                                    # not changed without its record
    _nothing(item)


def test_a_comment_that_cannot_be_written_takes_the_change_and_the_log_row_back(people, item, monkeypatch):
    from apps.core.services import comment_stamp

    def fails(*args, **kwargs):
        raise RuntimeError('no comment')
    monkeypatch.setattr(comment_stamp, 'append_comment', fails)
    with pytest.raises(RuntimeError):
        _set(people['admin'], item, 'item', cost={**item.cost, 'last': 46})
    monkeypatch.undo()
    assert _cost(item)['last'] == 45
    _nothing(item)


# ── who ─────────────────────────────────────────────────────────────────

def test_an_agents_change_gets_the_log_row_and_its_cost_log_entry_as_before_and_no_second_note(people, item):
    _set(people['agent'], item, 'item', cost={**item.cost, 'standard': 4.25}, _reason='the catalog says so')
    [row] = _rows(item)
    assert row.user_id == people['agent'].pk
    assert row.config['changes'] == {'cost.standard': {'old': 40, 'new': 4.25}}
    assert row.config['details'] == {'ida': item.ida, 'how': 'typed on the item', 'reason': 'the catalog says so',
                                     'by_agent': True}
    assert _notes(item) == []                                           # cost.log is the note on the record
    [entry] = _log(item)                                                # and it is what it was before this ruling
    assert (entry['path'], entry['old'], entry['new'], entry['by'], entry['why']) == (
        'cost.standard', 40, 4.25, people['agent'].pk, 'set by an agent')
    assert set(entry) == {'dt', 'path', 'old', 'new', 'by', 'by_name', 'times', 'why', 'low', 'high'}


def test_our_own_code_and_a_clone_change_no_cost_by_hand(people, item):
    from apps.core.services.record_clone import clone
    save_record(Actor.system(), {'id': item.pk, 'cost': {**item.cost, 'last': 60}}, model_key='item')   # a load, a command
    assert _cost(item)['last'] == 60
    copy = Item.objects.get(pk=clone(_as(people['admin']), 'item', item)['clone_id'])
    assert copy.cost['standard'] == 40                                  # a copy of the source's figure, not typed
    _nothing(item, copy)


# ── not by hand ─────────────────────────────────────────────────────────

def _received_by(person, record, qty, unit):
    """A purchase received by a signed-in person, through the door."""
    from apps.transactions.models import Purchase, PurchaseLine, Receipt
    po = Purchase.objects.create(vendor_id=_complete_vendor().pk, terms='N30')
    pol = PurchaseLine.objects.create(purchase=po, item={'item_id': record.pk, 'description': record.name},
                                      quantity={'active': qty, 'staged': qty}, cost={'unit': unit, 'precision': 2})
    out = run_command(_as(person), 'to_receipt', 'purchase', po.pk, {'lines': [{'line_id': pol.pk}]})
    return Receipt.objects.get(pk=out['receipt_id'])


def test_a_receipt_a_receipt_that_ends_a_sale_and_a_recalculation_write_nothing(people):
    from apps.products.services.inventory.inventory_layers import recalc_average_cost
    record = _typed_before()
    receipt = _received_by(people['owner'], record, 10, 6.0)            # offers its price
    assert _cost(record)['last'] == 6.0
    save_record(_as(people['owner']), {'id': receipt.pk, 'status': 'canceled'}, model_key='receipt')    # gives it back
    assert _cost(record)['last'] == 3.57
    _received_by(people['owner'], record, 10, 7.0)
    _sell(record, 3)                                                    # the average is worked out again
    recalc_average_cost(record.pk)
    _end(_receive(record, 5, 8.0), 'delete')
    assert _cost(record)['last'] == 7.0
    _nothing(record)


def test_products_0036_writes_nothing():
    from tests.test_migrations_on_a_used_database import _migrate
    from tests.test_products_0036_an_item_received_before_takes_its_last_cost import NAME, _as_the_old_code_left_it
    record = _typed_before()
    _receive(record, 5, 7.25)
    _as_the_old_code_left_it(record)
    _migrate('products', NAME)
    assert _cost(record)['last'] == 7.25                                # the upgrade's fill
    _nothing(record)


# ── an inventory adjustment that names a new cost ───────────────────────

def _do(person, verb, wo, **payload):
    return run_command(_as(person), verb, 'workorder', wo.pk, payload)


def test_an_adjustment_of_cost_completed_leaves_the_comment_and_the_row_naming_the_adjustment(people):
    record = _posted_stock((10, 4.0))
    Item.objects.filter(pk=record.pk).update(cost={**_cost(record), 'last': 5.6})    # a figure a person typed
    wo = adjustment((record, {'new_cost': 4.78}), reason='Recount of the landed cost')
    shown = _do(people['owner'], 'adjustment_preview', wo)
    assert shown['missing'] == []
    _nothing(record)                                                    # a preview keeps nothing
    _do(people['owner'], 'complete', wo, stamp=shown['stamp'])
    wo.refresh_from_db()
    cost = _cost(record)
    assert cost['avg'] == 4.78 and cost['last'] == 5.6                  # no receipt's layer: nothing offers a last cost
    [note] = _notes(record)
    assert note['mgs'] == (f'Cost changed by hand (inventory adjustment {wo.ida}): cost.avg 4 → 4.78. '
                           'Reason: Recount of the landed cost')
    assert note['user_id'] == people['owner'].pk
    [row] = _rows(record)
    assert row.user_id == people['owner'].pk and row.config['changes'] == {'cost.avg': {'old': 4.0, 'new': 4.78}}
    line = wo.lines.get()
    assert row.config['details'] == {
        'ida': record.ida, 'how': 'inventory adjustment', 'reason': 'Recount of the landed cost', 'by_agent': False,
        'source': {'model': 'workorder', 'id': wo.pk, 'ida': wo.ida, 'line_id': line.pk}}
    clean(record)


def test_an_adjustment_of_cost_on_received_stock_says_the_last_cost_it_wrote_over_too(people):
    """Defect 44 is not a defect (Q908): the adjustment's cost replaces a typed last cost, and says so."""
    record = _typed_before()
    _receive(record, 10, 4.0)
    record.refresh_from_db()
    _set(people['admin'], record, 'item', cost={**record.cost, 'last': 5.6}, _reason='quote from the vendor')
    wo = adjustment((record, {'new_cost': 4.78, 'reason': 'priced by the count'}))
    shown = _do(people['owner'], 'adjustment_preview', wo)
    _do(people['owner'], 'complete', wo, stamp=shown['stamp'])
    wo.refresh_from_db()
    assert (_cost(record)['avg'], _cost(record)['last']) == (4.78, 4.78)
    typed, adjusted = _notes(record)
    assert typed['mgs'] == 'Cost changed by hand (typed on the item): cost.last 4 → 5.6. Reason: quote from the vendor'
    assert adjusted['mgs'] == (f'Cost changed by hand (inventory adjustment {wo.ida}): cost.avg 4 → 4.78, '
                               'cost.last 5.6 → 4.78. Reason: priced by the count')
    assert [r.config['details']['how'] for r in _rows(record)] == ['typed on the item', 'inventory adjustment']
    checked = check_balances()
    assert checked['balanced'], [f['message'] for f in checked['findings']]


def test_an_adjustment_of_quantity_alone_and_one_refused_write_nothing(people):
    record = _posted_stock((10, 4.0))
    wo = adjustment((record, {'new_quantity': 7}))
    shown = _do(people['owner'], 'adjustment_preview', wo)
    _do(people['owner'], 'complete', wo, stamp=shown['stamp'])
    _nothing(record)
    again = adjustment((record, {'new_cost': 5}))
    with pytest.raises(Refused) as refused:                             # completed on a stamp that is not the preview's
        _do(people['owner'], 'complete', again, stamp='not-the-preview')
    assert refused.value.code == 'changed_since_preview'
    assert _cost(record)['avg'] == 4.0
    _nothing(record)


def test_an_adjustment_completed_by_our_own_code_is_not_by_hand():
    from tests.test_inventory_adjustment import finish
    record = _posted_stock((10, 4.0))
    finish(adjustment((record, {'new_cost': 4.5})))
    assert _cost(record)['avg'] == 4.5
    _nothing(record)


# ── reading it back ─────────────────────────────────────────────────────

def _listed(client, query=''):
    answer = client.get(f'/wcapi/log/?purpose=audit&action={cost_by_hand.ACTION}{query}', secure=True)
    if answer.status_code != 200:
        return answer.status_code
    data = answer.json()['data']
    return data['results'] if isinstance(data, dict) and 'results' in data else data


# Who reads the Log is as it was: a Log row is written at security level 0, which only an admin and a superuser
# read (access.level_q), whatever the role's list says; the other employee roles and a rep are listed the purposes
# alice and quiz. An agent's list names the whole Log and the level keeps every row the server wrote from it.
@pytest.mark.parametrize('role, reads', [('superuser', True), ('admin', True), ('agent', False), ('accounting', False),
                                         ('sales', False), ('warehouse', False), ('rep', False)])
def test_the_log_rows_are_listed_by_purpose_and_action_to_the_roles_that_read_the_log(shipped_access, people, item, role, reads):
    from tests.conftest import ItemFactory
    other = ItemFactory(cost={'standard': 1}, security_level=1)
    _set(people['admin'], item, 'item', **{'cost.last': 46, '_reason': 'typo'})
    _set(people['admin'], other, 'item', **{'cost.standard': 2})
    _set(people['admin'], other, 'item', name='Not a cost')            # an ordinary audit row, action updated
    assert len(_rows()) == 2
    _person, client = login(role, **({'is_superuser': True} if role == 'superuser' else {}))
    rows = _listed(client)
    if not reads:
        assert rows == [], rows                                         # the role is listed no audit entry
        return
    assert [(r['model_name'], r['record_id'], r['action']) for r in rows] == [        # newest first
        ('item', other.pk, cost_by_hand.ACTION), ('item', item.pk, cost_by_hand.ACTION)]
    [one] = _listed(client, f'&model_name=item&record_id={item.pk}')
    assert one['config']['changes'] == {'cost.last': {'old': 45, 'new': 46}}
    assert one['config']['details']['reason'] == 'typo' and one['user_id'] == people['admin'].pk
    assert one['dt_created'] > 0


def test_a_log_has_no_metadata_and_other_entries_are_written_and_validate_as_before():
    """A Log is a CoreModel: comments, config and refs, and no metadata (a column there is a schema migration)."""
    from apps.core.models.log_pydantic import LogConfig
    assert 'metadata' not in {f.name for f in Log._meta.concrete_fields}
    assert {'comments', 'config', 'refs', 'action', 'user_id', 'model_name', 'record_id'} <= {f.name for f in Log._meta.concrete_fields}
    plain = Log.write('audit', 'updated', model_name='order', record_id=7, changes={'status': {'old': 'a', 'new': 'b'}},
                      details={'ip_address': 'none', 'anything': {'a': 1}})
    plain.refresh_from_db()
    assert plain.comments == {} and plain.config['details'] == {'ip_address': 'none', 'anything': {'a': 1}}
    bare = Log.write('alice', 'system', name='a note')
    for row in (plain, bare):
        LogConfig.model_validate(row.config)                            # details is still any dict, or none


def test_the_details_are_what_the_definition_declares():
    from apps.core.models.log_pydantic import CostChangedByHand
    from pydantic import ValidationError
    assert set(CostChangedByHand.model_fields) == {'ida', 'how', 'reason', 'source', 'by_agent'}
    with pytest.raises(ValidationError):
        CostChangedByHand(how='typed on the item', another='key')
    assert 'purpose=audit' in cost_by_hand.how_to_list() and cost_by_hand.ACTION in cost_by_hand.how_to_list()
