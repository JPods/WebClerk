"""Bill, Q840: "a journalized workorder is frozen. Users will have to reverse it by issuing a negative workorder similar
to a credit memo (negative invoice)." A build line of − runs the build the other way through the same Complete and the
same journal: what was made leaves, its parts and labor come back, and the two together leave nothing.

The build: 10 Bike, each 2 Wheel + 1 Seat + 0.5 h Labor.
  Wheels in stock: 12 at 8.00, then 28 at 9.00 (oldest first). Seats: 20 at 5.00. Labor 20.00 an hour.
  20 wheels = 12 x 8 + 8 x 9 = 168; 10 seats = 50; 5 h = 100. Together 318, so a Bike is 31.80.
  GL: inventory +318 - 168 - 50 = +100, labor applied -100, WIP 0.
"""
from collections import defaultdict
from decimal import Decimal

import pytest

from apps.accounts.models import GlJournal
from apps.core.models import Pending
from apps.core.services.balance_checker import check_balances
from apps.core.services.delete import delete_record
from apps.core.services.door import Refused
from apps.core.services.save import save_record
from apps.core.services.verbs import run_command
from apps.products.services.inventory.inventory_layers import create_layer, stock_values
from apps.transactions.models import WorkOrder, WorkOrderLine
from tests.test_what_keeps_a_document_out_of_the_gl import admin  # noqa: F401
from tests.test_workorder_build import _bom, _item, _q, _run, _wo

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]
INVENTORY, LABOR, WIP = '1200-inventory', '2160-labor_applied', '1210-work_in_process'
SCRAP, VARIANCE = '5300-scrap_shrinkage', '5310-inventory_cost_variance'


def _more(item, qty, cost):
    from apps.products.models import Warehouse
    create_layer(item.pk, Warehouse.objects.order_by('id').first().pk, Decimal(qty), Decimal(cost), reason='test stock')
    Pending.objects.create(model_name='item', record_id=str(item.pk), purpose='inventory-opening', changes={'on_hand': float(qty)})


@pytest.fixture
def bike():
    from apps.products.models import Warehouse
    Warehouse.objects.create(code='WH1', name='Main')
    items = {'bike': _item('Bike'), 'wheel': _item('Wheel', stock='12', cost='8'), 'seat': _item('Seat', stock='20', cost='5'),
             'labor': _item('Labor', cost='20', not_tracked=True)}
    _more(items['wheel'], '28', '9')
    _bom(items['bike'], items['wheel'], '2')
    _bom(items['bike'], items['seat'], '1')
    _bom(items['bike'], items['labor'], '0.5')
    return items


def _done(wo, line, depth=1, post=True):
    _run('expand', wo, line_id=line.pk, depth=depth)
    out = _run('complete', wo)
    if post:
        _run('journalize', wo)
    wo.refresh_from_db()
    return out


def _built(item, qty=10, **how):
    wo, line = _wo(item, qty)
    _done(wo, line, **how)
    return wo


def _negative(item, qty, of=None):
    wo, line = _wo(item, qty)
    if of is not None:
        WorkOrder.objects.filter(pk=wo.pk).update(parent_model='workorder', parent_id=of.pk)
        wo.refresh_from_db()
    return wo, line


def _stock(items):
    """{name: (on hand, value of its layers, on workorders)}"""
    values = stock_values([i.pk for i in items.values()])
    return {name: (_q(i), float(values.get(i.pk, 0)), _q(i, 'on_wo')) for name, i in items.items() if name != 'labor'}


def _gl(*workorders):
    net = defaultdict(float)
    for r in GlJournal.objects.filter(source_id__in=[w.pk for w in workorders], source_model='workorder'):
        net[r.account] += float(r.debit or 0) - float(r.credit or 0)
    return {a: round(v, 2) for a, v in net.items() if round(v, 2)}


def _clean():
    result = check_balances()
    assert result['balanced'] and not result['findings'], result['findings']


def _refused(verb, wo, code, **payload):
    before = Pending.objects.count()
    with pytest.raises(Refused) as refused:
        _run(verb, wo, **payload)
    assert refused.value.code == code and Pending.objects.count() == before
    return refused.value


START = {'bike': (0, 0, 0), 'wheel': (40, 12 * 8 + 28 * 9, 0), 'seat': (20, 100, 0)}


def test_a_build_and_its_negative_leave_nothing(bike):
    assert _stock(bike) == START
    wo = _built(bike['bike'])
    assert _stock(bike) == {'bike': (10, 318, 0), 'wheel': (20, 20 * 9, 0), 'seat': (10, 50, 0)}
    assert _gl(wo) == {INVENTORY: 100, LABOR: -100}
    back, line = _negative(bike['bike'], -10, of=wo)
    assert _q(bike['bike'], 'on_wo') == -10                              # a plan to take 10 back
    _done(back, line)
    lines = sorted((l.line_type, l.item_fk_id, l.quantity['active'], l.quantity['remaining']) for l in back.lines.all())
    assert lines == sorted([('build', bike['bike'].pk, -10, 0), ('consume', bike['wheel'].pk, 20, 0),
                            ('consume', bike['seat'].pk, 10, 0), ('consume', bike['labor'].pk, 5, 0)])
    assert _gl(back) == {INVENTORY: -100, LABOR: 100}                    # the mirror, and no variance
    assert _stock(bike) == START and _gl(wo, back) == {} and back.dt_journaled
    # every move has its Pending: the build line and the two parts of each workorder, applied
    moves = Pending.objects.filter(config__source_type='workorder', changes__has_key='on_hand')
    assert moves.count() == 6 and not moves.filter(dt_processed=0).exists()
    _clean()


def test_part_of_it_and_then_the_rest(bike):
    """-4: 4 x 31.80 = 127.20 of bikes out; the last 8 wheels taken come back first, 8 x 9 = 72, with 4 seats (20) and
    2 h (40): 132. The 4.80 between is the average the bike was carried at, and goes to variance until the rest is back.
    -6: 190.80 out; 12 x 8 + 30 + 60 = 186 back, and the 4.80 is gone."""
    wo = _built(bike['bike'])
    first, line = _negative(bike['bike'], -4, of=wo)
    _done(first, line)
    assert _stock(bike) == {'bike': (6, pytest.approx(190.8), 0), 'wheel': (28, 28 * 9, 0), 'seat': (14, 70, 0)}
    assert _gl(first) == {INVENTORY: -35.2, LABOR: 40, VARIANCE: -4.8}   # -127.20 + 72 + 20
    _clean()
    rest, line = _negative(bike['bike'], -6, of=wo)
    _done(rest, line)
    assert _gl(rest) == {INVENTORY: -64.8, LABOR: 60, VARIANCE: 4.8}     # -190.80 + 96 + 30
    assert _stock(bike) == START and _gl(wo, first, rest) == {}
    _clean()
    more, line = _negative(bike['bike'], -1, of=wo)
    _run('expand', more, line_id=line.pk, depth=1)
    assert 'made 0 of BIKE that are not yet taken back' in _refused('complete', more, 'more_than_made').message


def test_a_full_bom_with_scrap_is_taken_apart(bike):
    """A Trike of 1 Bike-frame sub-assembly: Trike = 1 Hub; Hub = 3 Wheel (scrap 0.1) + 1 Seat. Build 4."""
    hub, trike = _item('Hub'), _item('Trike')
    _bom(trike, hub, '1')
    _bom(hub, bike['wheel'], '3', scrap='0.1')
    _bom(hub, bike['seat'], '1')
    items = {**bike, 'hub': hub, 'trike': trike}
    wo = _built(trike, 4, depth=0)
    # wheels 12 x 8 = 96 into the hubs, 1.2 at 9 = 10.80 scrapped; seats 20. A trike is 116 / 4 = 29.
    assert _gl(wo) == {INVENTORY: -10.8, SCRAP: 10.8}
    assert _stock(items)['trike'] == (4, 116, 0) and _stock(items)['hub'] == (0, 0, 0)
    back, line = _negative(trike, -4, of=wo)
    _done(back, line, depth=0)
    assert _stock(items) == {**START, 'hub': (0, 0, 0), 'trike': (0, 0, 0)} and _gl(wo, back) == {}
    _clean()


def _three_used(bike):
    """3 bikes used in another build: 7 of the 10 are on hand."""
    used, line = _wo(_item('Tandem'), 1)
    WorkOrderLine.objects.create(workorder=used, line_type='consume', item={'item_id': bike['bike'].pk},
                                 item_fk_id=bike['bike'].pk, quantity={'active': 3})
    _run('complete', used)
    _run('journalize', used)


def test_what_is_on_hand_is_taken_back_and_the_rest_is_said(admin, bike):  # noqa: F811
    """Q845: "allow only the quantity on hand and inform the user." 10 asked, 7 there: 7 go, with 14 wheels, 7 seats, 3.5 h."""
    wo = _built(bike['bike'])
    _three_used(bike)
    back, line = _negative(bike['bike'], -10, of=wo)
    said = _done(back, line)['messages']
    assert said[0].startswith('BIKE: asked 10, 7 on hand, took back 7; 3 not reversed.') and len(said) == 1
    assert all(means in said[0] for means in ('Adjust Inventory', 'Value Found Stock', 'manual journal entry'))
    assert {l.item_fk_id: l.quantity['active'] for l in back.lines.all()} == {
        bike['bike'].pk: -7, bike['wheel'].pk: 14, bike['seat'].pk: 7, bike['labor'].pk: 3.5}
    assert _stock(bike)['bike'] == (0, 0, 0) and _stock(bike)['wheel'][0] == 34 and _stock(bike)['seat'][0] == 17
    assert any('asked 10, 7 on hand, took back 7; 3 not reversed.' in c['mgs'] for c in back.comments['process'])
    rest, line = _negative(bike['bike'], -3, of=wo)
    _run('expand', rest, line_id=line.pk, depth=1)
    held = _stock(bike)
    refused = _refused('complete', rest, 'made_units_gone')
    assert 'asked 3, none on hand' in refused.message and 'Adjust Inventory' in refused.message and _stock(bike) == held
    # someone with the authority puts them on hand by a count; then the rest is taken back, and no more than was made
    from tests.test_stock_count_workorder import _count_wo
    WorkOrderLine.objects.create(workorder=_count_wo(), line_type='count', item={'item_id': bike['bike'].pk},
                                 item_fk_id=bike['bike'].pk, quantity={'active': 5}, cost={'unit': 31.8})
    assert _q(bike['bike']) == 5
    _run('complete', rest)
    assert _q(bike['bike']) == 2 and _stock(bike)['wheel'][0] == 40 and _stock(bike)['seat'][0] == 20
    more, line = _negative(bike['bike'], -1, of=wo)
    _run('expand', more, line_id=line.pk, depth=1)
    _refused('complete', more, 'more_than_made')


def test_by_hand_too_only_what_is_on_hand_and_its_parts_in_proportion(bike):
    _built(bike['bike'])
    _three_used(bike)
    wo, said = _by_hand(bike['bike'], -10, (bike['wheel'], 20))
    assert said[0].startswith('BIKE: asked 10, 7 on hand, took back 7; 3 not reversed.')
    assert said[1].startswith('Takes 7 BIKE worth 222.60 out of stock. Returns 14 WHEEL worth 126.00.')
    assert _stock(bike)['bike'] == (0, 0, 0) and _stock(bike)['wheel'][0] == 34


def _by_hand(item, qty, *parts):
    """A negative workorder that names none, with the parts a person entered: (item, quantity)."""
    wo, _ = _negative(item, qty)
    for part, n in parts:
        WorkOrderLine.objects.create(workorder=wo, line_type='consume', item={'item_id': part.pk}, item_fk_id=part.pk, quantity={'active': n})
    out = _run('complete', wo)
    _run('journalize', wo)
    wo.refresh_from_db()
    return wo, out['messages']


def _advice(wo):
    result = check_balances()
    assert result['balanced']
    found, = [f for f in result['findings'] if f['check'] == 'workorder.parts_by_hand']
    assert found['record_id'] == wo.pk and len(result['findings']) == 1
    return found['message']


def test_naming_none_the_parts_are_entered_by_hand_and_what_it_did_is_said(bike):
    """Bikes leave by their own layers (318); the parts come back at their average now: the 20 wheels left are all at 9,
    so 20 x 9 = 180, seats 50, labor 5 h x 20 = 100: 330. The 12 between goes to variance."""
    _built(bike['bike'])
    back, said = _by_hand(bike['bike'], -10, (bike['wheel'], 20), (bike['seat'], 10), (bike['labor'], 5))
    assert _gl(back) == {INVENTORY: -88, LABOR: 100, VARIANCE: -12}
    assert _stock(bike) == {'bike': (0, 0, 0), 'wheel': (40, 40 * 9, 0), 'seat': (20, 100, 0)}
    assert said == ['Takes 10 BIKE worth 318.00 out of stock. Returns 20 WHEEL worth 180.00, 10 SEAT worth 50.00, 5 LABOR worth '
                    '100.00. 12.00 goes to inventory cost variance: more came back than went out.']
    assert said[0] in back.comments['process'][-1]['mgs'] or said[0] in ' '.join(c['mgs'] for c in back.comments['process'])
    assert said[0] in _advice(back)


def test_naming_none_it_returns_nothing_by_itself(bike):
    """No part is derived from the bill of materials: 2 bikes of 31.80 are out, nothing is back, 63.60 is variance."""
    _built(bike['bike'])
    held = _stock(bike)
    wo, line = _negative(bike['bike'], -2)
    refused = _refused('expand', wo, 'parts_by_hand', line_id=line.pk, depth=1)
    assert _stock(bike) == {**held, 'bike': (10, pytest.approx(318), -2)}
    assert 'add a line for each part' in refused.message and 'Return to Bill of Materials' in refused.message
    said = _run('complete', wo)['messages']
    _run('journalize', wo)
    assert said == ['Takes 2 BIKE worth 63.60 out of stock. Returns no parts. 63.60 goes to inventory cost variance: less came back than went out.']
    assert _stock(bike) == {**held, 'bike': (8, pytest.approx(254.4), 0)} and _gl(wo) == {INVENTORY: -63.6, VARIANCE: 63.6}
    _advice(wo)


def test_naming_none_any_part_is_allowed_and_said(bike):
    """1 bike (31.80) out, 500 wheels at 9 = 4,500 in: the owner allows it, and it is said in the answer and in the advice."""
    _built(bike['bike'])
    wo, said = _by_hand(bike['bike'], -1, (bike['wheel'], 500))
    assert 'Returns 500 WHEEL worth 4500.00. 4468.20 goes to inventory cost variance: more came back' in said[0]
    assert _stock(bike)['wheel'][0] == 520 and _gl(wo) == {INVENTORY: 4468.2, VARIANCE: -4468.2}
    assert '500 WHEEL' in _advice(wo)


def test_a_part_with_no_average_comes_back_at_its_standard_and_says_so(bike):
    _built(bike['bike'])
    _built(bike['bike'])                                                 # no wheel or seat is left
    _, said = _by_hand(bike['bike'], -1, (bike['wheel'], 2), (bike['seat'], 1))
    assert len(said) == 3 and all('has no average cost' in m and 'standard cost' in m for m in said[:2])
    assert _stock(bike)['wheel'] == (2, 16, 0)


# ── naming the original: its parts, in proportion, and no more ──

def _expanded(item, qty, of):
    wo, line = _negative(item, qty, of=of)
    _run('expand', wo, line_id=line.pk, depth=1)
    return wo


def _set(wo, item, qty):
    line = wo.lines.get(item_fk_id=item.pk)
    line.quantity = {**line.quantity, 'active': qty}
    line.save()


def test_more_of_a_part_than_the_original_used_is_refused(bike):
    wo = _built(bike['bike'])
    back = _expanded(bike['bike'], -1, wo)
    held = _stock(bike)
    for qty in (500, 2.001):
        _set(back, bike['wheel'], qty)
        refused = _refused('complete', back, 'more_than_used')
        assert '1 of BIKE from Workorder' in refused.message and 'used 2, and this gives back' in refused.message
        assert 'names no parent, and enter its parts by hand' in refused.message
    _set(back, bike['wheel'], 2)
    gold = _item('Gold', stock='1', cost='1000')
    line = WorkOrderLine.objects.create(workorder=back, line_type='consume', item={'item_id': gold.pk}, item_fk_id=gold.pk, quantity={'active': 5})
    assert 'used none, and this gives back 5' in _refused('complete', back, 'more_than_used').message
    line.delete()
    assert _q(gold) == 1 and _stock(bike)['bike'][0] == held['bike'][0]
    _run('complete', back)
    assert _stock(bike)['wheel'][0] == 22


def test_fewer_parts_than_it_used_is_allowed_and_said(bike):
    """1 bike of 31.80 back with 1 wheel (9), a seat (5) and labor (10): 7.80 is variance."""
    back = _expanded(bike['bike'], -1, _built(bike['bike']))
    _set(back, bike['wheel'], 1)
    said = _run('complete', back)['messages']
    assert said == ['WHEEL: 1 of the 2 used came back; the value of the rest goes to variance.']
    _run('journalize', back)
    assert _gl(back) == {INVENTORY: -17.8, LABOR: 10, VARIANCE: 7.8}


@pytest.mark.parametrize('made, takes', [(3, (1, 1, 1)), (7, (2, 2, 3)), (3, (3,)), (3, (2, 1))])
@pytest.mark.parametrize('batch', [False, True])
def test_the_parts_of_every_reversal_add_up_to_what_was_used(bike, made, takes, batch):
    """A bolt per batch of 3 is 0.3333 a unit: the last one gives back 0.3334. 0.3333 of a seat a unit likewise."""
    jig, bolt = _item('Jig'), _item('Bolt', stock='50', cost='0.37')
    _bom(jig, bolt, '1', **({'per_batch': True} if batch else {}))
    _bom(jig, bike['seat'], '0.3333')
    items = {'jig': jig, 'bolt': bolt, 'seat': bike['seat']}
    start = _stock(items)
    wo, backs = _built(jig, made), []
    for qty in takes:
        back, line = _negative(jig, -qty, of=wo)
        _done(back, line)
        backs.append(back)
    assert _stock(items) == start and _gl(wo, *backs) == {}
    _clean()


def test_what_it_names_must_have_made_it(bike):
    other = _built(bike['seat'], 1, post=False)
    back, line = _negative(bike['bike'], -1, of=other)
    assert 'did not make BIKE' in _refused('expand', back, 'reverses_nothing', line_id=line.pk).message
    wo = _built(bike['bike'], 1)
    bare, line = _negative(bike['bike'], -1, of=wo)
    assert 'Expand its build line first' in _refused('complete', bare, 'parts_missing').message


def test_a_build_that_ran_short_is_not_reversed_by_name(bike):
    """25 bikes want 50 wheels and 25 seats; 40 and 20 are there. What never came from a layer has none to go back to."""
    wo = _built(bike['bike'], 25)
    back, line = _negative(bike['bike'], -5, of=wo)
    _run('expand', back, line_id=line.pk, depth=1)
    held = _stock(bike)
    assert 'Receive the missing goods first' in _refused('complete', back, 'original_was_short').message
    assert _stock(bike) == held


# ── frozen ──

@pytest.fixture
def posted(bike):
    return _built(bike['bike'])


def test_a_journalized_workorder_is_frozen(admin, bike, posted):  # noqa: F811
    held, rows = _stock(bike), GlJournal.objects.count()
    part = posted.lines.get(item_fk_id=bike['seat'].pk)
    lines = {'a quantity': {'id': part.pk, '_dirty': True, 'quantity': {**part.quantity, 'active': -9}},
             'a cost': {'id': part.pk, '_dirty': True, 'cost': {'unit': 99}},
             'a line taken off': {'id': part.pk, '_delete': True},
             'a line added': {'id': -1, 'line_type': 'consume', 'item': {'item_id': bike['seat'].pk}, 'quantity': {'active': 1}}}
    ways = {name: (lambda line=line: save_record(admin, {'id': posted.pk, 'lines': [line]}, model_key='workorder'))
            for name, line in lines.items()}
    ways |= {s: (lambda s=s: save_record(admin, {'id': posted.pk, 'status': s}, model_key='workorder')) for s in ('void', 'canceled', 'delete')}
    ways['close'] = lambda: run_command(admin, 'close', 'workorder', posted.pk, {'status': 'canceled', 'reason': 'not wanted'})
    ways['deleted'] = lambda: delete_record(admin, 'workorder', posted.pk)
    ways['expand'] = lambda: _run('expand', posted, line_id=posted.lines.get(line_type='build').pk, depth=1)
    for name, way in ways.items():
        with pytest.raises((Refused, ValueError)) as refused:
            way()
        if name in ('void', 'canceled', 'delete', 'close', 'deleted'):
            assert refused.value.code == 'must_be_reversed' and 'make a negative workorder' in refused.value.message, name
    assert _stock(bike) == held and GlJournal.objects.count() == rows and posted.lines.count() == 4


# ── the owner: "users will do what they choose" ──

def test_the_values_can_still_be_set_by_hand(admin, bike, posted):  # noqa: F811
    from apps.accounts.models import GlAccount
    from tests.test_stock_count_workorder import _count_wo
    account = GlAccount.objects.order_by('pk').first()
    def entry(other):
        run_command(admin, 'journal_entry', 'gl_account', account.pk, {'memo': 'zz moved by hand', 'lines': [
            {'account': SCRAP, 'debit': 18}, {'account': other, 'credit': 18}]})
    entry(INVENTORY)                                                     # Q844: allowed, and named by the balance check
    [found] = check_balances()['findings']
    assert found['check'] == 'gl.manual_inventory_entry' and '-18.00' in found['message']
    run_command(admin, 'reverse_entry', 'gl_journal', GlJournal.objects.get(account=SCRAP, debit=18).pk, {'reason': 'zz tried'})
    _clean()
    entry(VARIANCE)
    row = GlJournal.objects.filter(account=SCRAP, debit=18).latest('pk')
    run_command(admin, 'reverse_entry', 'gl_journal', row.pk, {'reason': 'zz typed twice'})
    assert GlJournal.objects.filter(reversal_of=row.pk).count() == 1
    count = _count_wo()                                                  # 2 bikes found, in at 0, then given their cost
    line = WorkOrderLine.objects.create(workorder=count, line_type='count', item={'item_id': bike['bike'].pk},
                                        item_fk_id=bike['bike'].pk, quantity={'active': 12}, cost={'unit': 31.8})
    from apps.products.models import InventoryLayer
    layer = InventoryLayer.objects.get(parent_model='workorderline', parent_id=line.pk)
    InventoryLayer.objects.filter(pk=layer.pk).update(cost={**layer.cost, 'landed': 0, 'unit_po': 0})
    run_command(admin, 'value_found', 'item', bike['bike'].pk, {'unit_cost': 30})
    assert _stock(bike)['bike'] == (12, pytest.approx(318 + 60), 0)
    posted.refresh_from_db()
    assert posted.dt_journaled and _gl(posted) == {INVENTORY: 100, LABOR: -100}


# ── a build is taken back once ──

def test_two_lines_of_one_workorder_do_not_take_the_same_units(bike):
    wo, other = _built(bike['bike']), _built(bike['bike'])
    back, line = _negative(bike['bike'], -10, of=wo)
    again = WorkOrderLine.objects.create(workorder=back, line_type='build', item={'item_id': bike['bike'].pk},
                                         item_fk_id=bike['bike'].pk, quantity={'active': -10})
    _run('expand', back, line_id=line.pk, depth=1)
    _run('expand', back, line_id=again.pk, depth=1)
    held = _stock(bike)
    assert 'made 0 of BIKE that are not yet taken back' in _refused('complete', back, 'more_than_made').message
    assert _stock(bike) == held and _q(bike['bike']) == 20
    back, line = _negative(bike['bike'], -10, of=other)
    _done(back, line)
    assert _q(bike['bike']) == 10


@pytest.mark.parametrize('away', ['another workorder', 'none', 'none to one'])
@pytest.mark.parametrize('post', [True, False])
def test_the_parent_of_a_finished_workorder_is_frozen(admin, bike, away, post):  # noqa: F811
    wo, other = _built(bike['bike']), _built(bike['bike'])
    if away == 'none to one':
        done, to = other, {'parent_model': 'workorder', 'parent_id': wo.pk}
        if not post:
            done, line = _wo(bike['seat'], 1)
            _done(done, line, post=False)
    else:
        done, line = _negative(bike['bike'], -10, of=wo)
        _done(done, line, post=post)
        to = {'parent_id': other.pk} if away == 'another workorder' else {'parent_model': '', 'parent_id': None}
    was = (done.parent_model, done.parent_id)
    with pytest.raises(Refused) as refused:
        save_record(admin, {'id': done.pk, **to}, model_key='workorder')
    assert (refused.value.status, refused.value.code) == (409, 'must_be_reversed') and 'Not moved: it stays on' in refused.value.message
    done.refresh_from_db()
    assert (done.parent_model, done.parent_id) == was
    if away != 'none to one':
        again, line = _negative(bike['bike'], -10, of=wo)
        with pytest.raises(Refused) as refused:
            _done(again, line)
        assert refused.value.code == 'more_than_made'


def test_an_open_workorder_may_change_its_parent(admin, bike):  # noqa: F811
    wo = _built(bike['bike'])
    plan, _ = _negative(bike['bike'], -1)
    save_record(admin, {'id': plan.pk, 'parent_model': 'workorder', 'parent_id': wo.pk}, model_key='workorder')
    save_record(admin, {'id': plan.pk, 'parent_model': '', 'parent_id': None}, model_key='workorder')


# ── a negative workorder is corrected by a new workorder ──

def test_the_way_out_a_negative_is_told_works(admin, bike):  # noqa: F811
    wo = _built(bike['bike'])
    held = _stock(bike)
    back, line = _negative(bike['bike'], -10, of=wo)
    _done(back, line)
    with pytest.raises(Refused) as refused:
        delete_record(admin, 'workorder', back.pk)
    said = refused.value.message
    assert refused.value.code == 'must_be_reversed' and 'make a new workorder that builds again' in said and 'no parent' in said
    assert 'names this one as its parent' not in said
    again = _built(bike['bike'], 10)                                     # as it says: + the quantity, no parent, expand, complete, journalize
    assert _stock(bike) == held and _gl(wo, back, again) == {INVENTORY: 100, LABOR: -100}
    second, line = _negative(bike['bike'], -10, of=again)                # and that one is reversed like any build
    _done(second, line)
    assert _stock(bike) == START
    _clean()


# ── the pair posts one value, whatever the layers cost since ──

def _recost(admin, receipt, line, unit):  # noqa: F811
    save_record(admin, {'id': receipt.pk, 'lines': [{'id': line.pk, '_dirty': True, 'cost': {'unit': unit}}]}, model_key='receipt')


@pytest.mark.parametrize('takes', [(5,), (2, 3), (2, 2, 1)])
@pytest.mark.parametrize('first', ['build', 'negative'])
def test_a_part_recosted_since_is_reversed_at_what_the_build_posted(admin, takes, first):  # noqa: F811
    """5 parts received at 10 on an open receipt, 5 Made of one each: inventory +50 the Made, -50 the parts. Then the
    receipt is corrected to 20 a part.
      The negative: -50 the Made; the parts come back at the 50 posted, not 5 x 20 = 100, which left 50 in inventory
      against variance. Taking back 2 and 3: 20 + 30 = 50. The pair is 0 in every account.
      The receipt posts 5 x 20 = 100. GL inventory 100 = the layers 5 x 20 = 100."""
    from tests.test_a_received_receipt_is_reversed_not_ended import _gl as _all, _receipt
    part, line, receipt = _receipt(admin)
    made = _item('Made')
    _bom(made, part, '1')
    wo = _built(made, 5, post=first == 'build')
    if first == 'build':
        assert _gl(wo) == {}                                             # 50 in, 50 out, one account
        _recost(admin, receipt, line, 20)
    backs = []
    for qty in takes:
        back, build = _negative(made, -qty, of=wo)
        _done(back, build)
        assert _gl(back) == {}
        backs.append(back)
    if first == 'negative':                                              # the negative posted at 10, the build after it at 20
        _recost(admin, receipt, line, 20)
        _run('journalize', wo)
    assert _gl(wo, *backs) == {}
    run_command(admin, 'journalize', 'receipt', receipt.pk, {})
    assert _all()[INVENTORY] == 100 and VARIANCE not in _all()
    assert _stock({'part': part, 'made': made}) == {'part': (5, 100, 0), 'made': (0, 0, 0)}
    _clean()


def test_labor_is_given_back_to_the_cent(bike):
    """3 Jigs of one third of an hour at 20.00: 0.3333 x 3 = 0.9999 h, 20.00. Back one at a time: 6.67 + 6.66 + 6.67."""
    jig = _item('Jig')
    _bom(jig, bike['labor'], '0.3333')
    wo, backs = _built(jig, 3), []
    for _ in range(3):
        back, line = _negative(jig, -1, of=wo)
        _done(back, line)
        backs.append(back)
    assert _gl(wo, *backs) == {}


def test_unjournalized_and_journalized_again_the_pair_is_still_nothing(admin, bike):  # noqa: F811
    wo = _built(bike['bike'])
    back, line = _negative(bike['bike'], -10, of=wo)
    _done(back, line)
    for one in (back, wo):
        run_command(admin, 'unjournalize', 'workorder', one.pk, {'reason': 'zz again'})
        _run('journalize', one)
    net = defaultdict(float)
    for r in GlJournal.objects.filter(source_id__in=[wo.pk, back.pk], source_model__startswith='workorder'):
        net[r.account] += float(r.debit or 0) - float(r.credit or 0)
    assert not {a: v for a, v in net.items() if round(v, 2)}
    _clean()
