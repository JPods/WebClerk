"""A workorder is not reversed by a negative one: its stock and values are corrected with an inventory adjustment (Bill, Q847:
"if we have an inventory adjustment window, we do not need the reversing of workorder behaviors"). A negative build is refused,
never made a positive, and a journalized workorder is frozen (Q834).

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
CORRECT = 'an inventory adjustment (a count workorder)'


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


def _built(item, qty=10):
    wo, line = _wo(item, qty)
    _run('expand', wo, line_id=line.pk, depth=1)
    _run('complete', wo)
    _run('journalize', wo)
    wo.refresh_from_db()
    return wo


def _stock(items):
    """{name: (on hand, value of its layers, on workorders)}"""
    values = stock_values([i.pk for i in items.values()])
    return {name: (_q(i), float(values.get(i.pk, 0)), _q(i, 'on_wo')) for name, i in items.items() if name != 'labor'}


def _gl(*workorders):
    net = defaultdict(float)
    for r in GlJournal.objects.filter(source_id__in=[w.pk for w in workorders], source_model='workorder'):
        net[r.account] += float(r.debit or 0) - float(r.credit or 0)
    return {a: round(v, 2) for a, v in net.items() if round(v, 2)}


@pytest.mark.parametrize('quantity', [-10, -0.5, '-10'])
def test_a_negative_build_is_refused_and_not_made_a_positive(admin, bike, quantity):  # noqa: F811
    built = _built(bike['bike'])
    wo, line = _wo(bike['bike'], 3)
    held, moves = _stock(bike), Pending.objects.count()
    sent = {'line_type': 'build', 'item': {'item_id': bike['bike'].pk}, 'quantity': {'active': quantity}}
    ways = [lambda: save_record(admin, {'id': wo.pk, 'lines': [{'id': -1, **sent}]}, model_key='workorder'),
            lambda: save_record(admin, {'id': wo.pk, 'lines': [{'id': line.pk, '_dirty': True, 'quantity': {'active': quantity}}]}, model_key='workorder'),
            lambda: save_record(admin, {'parent_model': 'workorder', 'parent_id': built.pk, 'lines': [{'id': -1, **sent}]}, model_key='workorder'),
            lambda: WorkOrderLine.objects.create(workorder=wo, item_fk_id=bike['bike'].pk, **sent)]
    for way in ways:
        with pytest.raises(Refused) as refused:
            way()
        assert (refused.value.status, refused.value.code) == (400, 'build_quantity') and CORRECT in refused.value.message
    assert [l.quantity['active'] for l in WorkOrderLine.objects.filter(line_type='build').order_by('pk')] == [10, 3]
    assert WorkOrder.objects.count() == 2 and Pending.objects.count() == moves and _stock(bike) == held


def test_the_build_by_hand(bike):
    assert _gl(_built(bike['bike'])) == {'1200-inventory': 100, '2160-labor_applied': -100}
    assert _stock(bike) == {'bike': (10, 318, 0), 'wheel': (20, 180, 0), 'seat': (10, 50, 0)}
    result = check_balances()
    assert result['balanced'] and not result['findings'], result['findings']


def test_a_journalized_workorder_is_frozen(admin, bike):  # noqa: F811
    posted = _built(bike['bike'])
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
        if name == 'a quantity':
            assert refused.value.code == 'journalized' and CORRECT in refused.value.message
        if name in ('void', 'canceled', 'delete', 'close', 'deleted'):
            assert refused.value.code == 'must_be_reversed' and CORRECT in refused.value.message, name
    assert _stock(bike) == held and GlJournal.objects.count() == rows and posted.lines.count() == 4


def test_a_completed_workorder_not_yet_journalized_keeps_its_lines(admin, bike):  # noqa: F811
    """It may be ended, which undoes its work (test_a_document_that_ends_gives_back_what_it_did.py)."""
    wo, line = _wo(bike['bike'], 2)
    _run('expand', wo, line_id=line.pk, depth=1)
    _run('complete', wo)
    ways = {'workorder_complete': {'lines': [{'id': line.pk, '_dirty': True, 'quantity': {'active': 3}}]}}
    for code, change in ways.items():
        with pytest.raises(Refused) as refused:
            save_record(admin, {'id': wo.pk, **change}, model_key='workorder')
        assert refused.value.code == code and CORRECT in refused.value.message
