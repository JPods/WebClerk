"""The inventory adjustment as a spreadsheet file out and a bundle in (Bill, Q847: "exporting the list of items with or
without BOM to be adjusted in a spreadsheet then. Loaded back via bundle records")."""
import csv
import importlib
import io
import json
import re
import uuid
from pathlib import Path

import pytest

from tests.command_roles import login, result, run, shipped_access  # noqa: F401
from tests.shipped_reports import report
from tests.test_bundle_rows_are_held import _boss, _bundle, _cmd, agents  # noqa: F401
from tests.test_inventory_adjustment import INVENTORY, SHRINK, VARIANCE, _posted_stock, adjustment, clean, dollars, finish, in_gl
from tests.test_stock_layers_follow_sales import _on_hand
from tests.test_what_a_connection_may_not_write_is_left_out import _approved
from tests.test_workorder_build import _bom, _item

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]
README = Path(__file__).resolve().parents[1] / 'apps/products/readmes/inventory_adjustment.md'


# ── out ─────────────────────────────────────────────────────────────────

def _list(client, ids, **params):
    return client.post('/wcapi/_manage/', {'action': 'inventory_adjustment_list', 'params': {'ids': ids, **params}}, format='json')


def _rows(response):
    assert response.status_code == 200, response.content
    body = response.json()
    answer = body.get('data', body)
    answer = answer.get('result', answer)
    return list(csv.DictReader(io.StringIO(answer['content'])))


@pytest.fixture
def cart():
    cart, wheel, bolt, labor = _item('Cart'), _item('Wheel', '40', '8'), _item('Bolt', '9', '0.5'), _item('Labor', cost='20', not_tracked=True)
    _bom(cart, wheel, '4')
    _bom(cart, bolt, '16')
    _bom(cart, labor, '1')
    type(cart).objects.update(security_level=1)          # staff see an item from level 1
    return cart, wheel, bolt


def test_the_list_without_and_with_the_parts(shipped_access, cart):  # noqa: F811
    top, wheel, bolt = cart
    client = login('warehouse')[1]
    [row] = _rows(_list(client, [top.pk]))
    assert (row['uuid'], row['ida'], row['on_hand'], row['new_quantity'], row['new_cost'], row['reason'], row['account']) == (
        str(top.uuid), 'CART', '0.0', '', '', '', '')
    rows = _rows(_list(client, [top.pk], with_bom=True))
    assert [(r['ida'], r['part_of'], r['on_hand'], r['cost']) for r in rows] == [
        ('CART', '', '0.0', '0.0'), ('WHEEL', 'CART', '40.0', '8.0'), ('BOLT', 'CART', '9.0', '0.5')]      # labor holds no stock
    # One selected itself is in its own place, once.
    rows = _rows(_list(client, [top.pk, wheel.pk], with_bom=True))
    assert [(r['ida'], r['part_of']) for r in rows] == [('CART', ''), ('BOLT', 'CART'), ('WHEEL', '')]


def test_a_name_that_reads_as_a_formula_is_text(shipped_access):  # noqa: F811
    item = _item('=1+1')
    [row] = _rows(_list(login('admin')[1], [item.pk]))
    assert row['name'] == "'=1+1"


@pytest.mark.parametrize('role, status', [('rep', 403), ('customer', 403), ('warehouse', 200), ('accounting', 200)])
def test_who_takes_the_list(shipped_access, cart, role, status):  # noqa: F811
    assert _list(login(role)[1], [cart[0].pk]).status_code == status


def test_nothing_selected_is_told(shipped_access):  # noqa: F811
    response = _list(login('admin')[1], [])
    assert response.status_code == 400 and 'Select the items' in response.content.decode()


def test_the_report_ships_and_an_installation_gets_the_same():
    from django.apps import apps
    from apps.core.models import Report, Setting
    shipped = report('RPT-ITEM-ADJUSTMENT-LIST')
    moved = importlib.import_module('apps.core.migrations.0129_inventory_adjustment_for_an_installation')
    assert {k: shipped[k] for k in moved.REPORT} == moved.REPORT == {k: report('RPT-ITEM-ADJUSTMENT-LIST', 'demo-bundle.json')[k] for k in moved.REPORT}
    init = json.loads((README.parents[3] / 'init-bundle.json').read_text())['settings']
    definition = {s['parent_model']: s['config'] for s in init if s['purpose'] == 'wc:model' and s['parent_model'].startswith('workorder')}
    assert definition['workorder']['layout']['form']['adjustment'] == moved.FORM
    from apps.core.services.field_leaves import model_leaves
    for model, leaves in moved.LEAVES.items():
        assert {p for p in model_leaves(model)['leaves'] if 'adjustment.' in p} == set(leaves) <= set(definition[model]['access']['sets']['all'])
    # An installation that runs: its report, its form and the line type; twice changes nothing.
    Report.objects.filter(ida=shipped['ida']).delete()
    Report.objects.create(ida='zz', name='zz', target_model='item')
    for model, config in definition.items():
        config = json.loads(json.dumps(config))
        if model == 'workorder':
            del config['layout']['form']['adjustment']
            config['access']['sets']['all'] = [p for p in config['access']['sets']['all'] if 'adjustment.' not in p]
        else:
            config['selectlists']['line_type'] = [o for o in config['selectlists']['line_type'] if o['value'] != 'restate']
        assert Setting.objects.filter(purpose='wc:model', parent_model=model).update(config=config) == 1
    for _ in range(2):
        moved.forward(apps, None)
        assert Report.objects.filter(ida=shipped['ida']).count() == 1
        now = {s.parent_model: s.config for s in Setting.objects.filter(purpose='wc:model', parent_model__startswith='workorder')}
        assert now['workorder']['layout']['form']['adjustment'] == moved.FORM
        assert set(moved.LEAVES['workorder']) <= set(now['workorder']['access']['sets']['all'])
        assert [o['value'] for o in now['workorder_line']['selectlists']['line_type']].count('restate') == 1


# ── in ──────────────────────────────────────────────────────────────────

def _example(*items):
    """The readme's own example, its item uuids filled in."""
    text = re.search(r'```json\n(.*?)```', README.read_text(), re.S)[1]
    for item in items:
        text = re.sub(r'<[^>"]*uuid[^>"]*>', str(item.uuid), text, count=1)
    return json.loads(text)['records']


def test_the_readmes_bundle_comes_in_open_and_complete_then_posts(client, django_user_model):
    from apps.accounts.models import GlJournal
    from apps.transactions.models import WorkOrder
    a, b = _posted_stock((10, 4.0)), _posted_stock((10, 4.0))
    posted = GlJournal.objects.count()
    bundle = _bundle(_example(a, b))
    _approved(client, django_user_model, bundle)
    status, answer, body = _cmd(client, bundle, 'import')
    assert status == 200 and answer['created'] == 1, body

    wo = WorkOrder.objects.get(uuid='5b0f8f0e-3a43-4d0c-9d55-0d6b1f5f7a01')
    assert (wo.kind, wo.dt_journaled) == ('count', 0) and wo.status != 'complete'
    assert [l.adjustment['on_hand'] for l in wo.lines.order_by('line_number')] == [10, 10]
    assert (_on_hand(a), _on_hand(b)) == (10, 10) and GlJournal.objects.count() == posted      # nothing moved

    shown = finish(wo)
    assert dollars(shown) == {INVENTORY: -2.0, SHRINK: 12.0, VARIANCE: -10.0} == in_gl(wo)      # -3 x 4; 10 x 1
    assert _on_hand(a) == 7
    clean(a, b)


def test_a_bundle_line_may_say_the_change_instead_of_the_new_quantity(client, django_user_model):
    """The readme and the design offer either; the reference check took "change" for an id and refused the bundle."""
    from apps.transactions.models import WorkOrder
    a, b = _posted_stock((10, 4.0)), _posted_stock((10, 4.0))
    [row] = _example(a, b)
    row['lines'][0]['adjustment'] = {'change': -3}
    bundle = _bundle([row])
    _approved(client, django_user_model, bundle)
    status, answer, body = _cmd(client, bundle, 'import')
    assert status == 200 and answer['created'] == 1, body
    wo = WorkOrder.objects.get(uuid=row['uuid'])
    assert wo.lines.order_by('line_number').first().adjustment['change'] == -3
    finish(wo)
    assert _on_hand(a) == 7


@pytest.mark.parametrize('change', [
    {'kind': 'production'}, {'kind': None}, {'status': 'complete'}, {'status': 'canceled'}, {'lines': []}, 'count', 'build'])
def test_no_other_workorder_comes_in(change):
    from apps.sync.services import bundle_import
    item = _posted_stock((10, 4.0))
    [row] = _example(item, item)
    if isinstance(change, str):
        row['lines'][0]['line_type'] = change
    else:
        row.update(change)
    with pytest.raises(bundle_import.Refused) as refused:
        bundle_import._records(_bundle([row]))
    assert refused.value.code == 'workorder_not_an_adjustment'


def test_a_bundle_does_not_reach_a_workorder_that_is_not_an_adjustment():
    from apps.sync.services import bundle_import
    from tests.test_workorder_build import _wo
    wo, _line = _wo(_item('Cart'), 1)
    for row in ({'model_name': 'workorder', 'uuid': str(wo.uuid), 'attention': 'x'},
                {'model_name': 'workorder', 'uuid': str(wo.uuid), 'kind': 'count',
                 'lines': [{'uuid': str(uuid.uuid4()), 'line_type': 'restate', 'adjustment': {}}]}):
        with pytest.raises(bundle_import.Refused) as refused:
            bundle_import._records(_bundle([row]))
        assert refused.value.code == 'workorder_not_an_adjustment'


def _row_for(wo, **says):
    """A row that names an adjustment that is here, and restates its line."""
    return {'model_name': 'workorder', 'uuid': str(wo.uuid), **says,
            'lines': [{'uuid': str(line.uuid), 'line_type': 'restate', 'adjustment': {'new_quantity': 8}} for line in wo.lines.all()]}


def _refused_row(row):
    from apps.sync.services import bundle_import
    with pytest.raises(bundle_import.Refused) as refused:
        bundle_import._records(_bundle([row]))
    return refused.value


@pytest.mark.parametrize('status', ['', 'new', 'planned'])
def test_a_row_changes_an_adjustment_that_is_still_open(status):
    from apps.sync.services import bundle_import
    wo = adjustment((_posted_stock((10, 4.0)), {'change': -1}))
    type(wo).objects.filter(pk=wo.pk).update(status=status)
    for says in ({}, {'status': 'planned'}, {'kind': 'count'}):
        assert bundle_import._records(_bundle([_row_for(wo, **says)]))


@pytest.mark.parametrize('status', ['signoff-request', 'no-journal', 'on-hold', 'locked', 'closed', 'canceled', 'complete'])
def test_a_row_does_not_set_an_adjustment_back_to_planned(status):
    """It was refused only at exactly "complete": a row saying "planned" lifted a signoff or no-journal hold and revived a
    canceled one."""
    wo = adjustment((_posted_stock((10, 4.0)), {'change': -1}))
    type(wo).objects.filter(pk=wo.pk).update(status=status)
    for says in ({'status': 'planned'}, {}):
        refused = _refused_row(_row_for(wo, **says))
        assert refused.code == 'adjustment_not_open'
        assert f'it is {status}' in refused.message and 'new uuid' in refused.message and str(wo.uuid) in refused.message
    wo.refresh_from_db()
    assert wo.status == status


@pytest.mark.parametrize('unjournalized', [False, True])
def test_a_row_does_not_reach_a_completed_adjustment_whatever_its_status_says_now(unjournalized):
    """Status is not locked by the journal, so a person may have moved it since. What was done decides: the entry, and
    after an unjournalize the lines that moved the stock."""
    item = _posted_stock((10, 4.0))
    wo = adjustment((item, {'change': -1}))
    finish(wo)
    if unjournalized:
        from tests.test_inventory_adjustment import do
        do('unjournalize', wo, reason='Wrong period')
    type(wo).objects.filter(pk=wo.pk).update(status='planned')
    wo.refresh_from_db()
    refused = _refused_row(_row_for(wo, status='planned'))
    assert refused.code == 'adjustment_not_open'
    assert ('it is complete' if unjournalized else 'it is journalized') in refused.message
    assert wo.lines.get().adjustment['change'] == -1 and _on_hand(item) == 9


def test_what_is_stored_decides_a_workorders_kind_not_the_row():
    """A row naming a production workorder with no lines and saying "kind": "count" passed, and the door then changed its
    kind (merged12 review, S12)."""
    from apps.sync.services import bundle_import
    from apps.transactions.models import WorkOrder
    item = _posted_stock((10, 4.0))
    restate = [{'uuid': str(uuid.uuid4()), 'line_type': 'restate', '_points_to': {'item': str(item.uuid)}, 'adjustment': {'new_quantity': 9}}]
    made = WorkOrder.objects.create()                         # a production workorder, no line on it yet
    assert made.kind != 'count'
    for says in ({'kind': 'count'}, {}):
        refused = _refused_row({'model_name': 'workorder', 'uuid': str(made.uuid), **says, 'lines': restate})
        assert refused.code == 'workorder_not_an_adjustment' and 'not an inventory adjustment' in refused.message
    # A stock count (kind count, count lines) is not an adjustment either.
    from tests.test_stock_count_workorder import _count, _count_wo
    count = _count_wo()
    _count(count, item, 10)
    assert _refused_row({'model_name': 'workorder', 'uuid': str(count.uuid), 'lines': restate}).code == 'workorder_not_an_adjustment'
    # And an adjustment stays one.
    wo = adjustment((item, {'change': -1}))
    for kind in ('production', None):
        assert _refused_row(_row_for(wo, kind=kind)).code == 'workorder_not_an_adjustment'
    assert bundle_import._records(_bundle([_row_for(wo)]))
    made.refresh_from_db()
    assert made.kind != 'count'


# ── the door, as a person ───────────────────────────────────────────────

def test_the_warehouse_makes_an_adjustment_through_the_door(shipped_access):  # noqa: F811
    from apps.core.models import Setting
    from apps.transactions.models import WorkOrder
    # The line type is a listed value of the shipped definition.
    init = json.loads((README.parents[3] / 'init-bundle.json').read_text())['settings']
    config, = [s['config'] for s in init if s['purpose'] == 'wc:model' and s['parent_model'] == 'workorder_line']
    Setting.objects.filter(purpose='wc:model', parent_model='workorder_line').update(config=config)
    item = _posted_stock((10, 4.0))
    client = login('warehouse')[1]
    made = client.post('/wcapi/workorder/', {}, format='json')
    assert made.status_code in (200, 201), made.content
    wo = WorkOrder.objects.order_by('-pk').first()
    response = client.put(f'/wcapi/workorder/{wo.pk}/', {
        'version': wo.version, 'kind': 'count', 'config': {'adjustment': {'reason': 'Count'}},
        'lines': [{'line_type': 'restate', 'item': {'item_id': item.pk}, 'adjustment': {'new_quantity': 8}}]}, format='json')
    assert response.status_code == 200, response.content
    shown = result(run(client, 'workorder', wo.pk, 'adjustment_preview'))
    assert dollars(shown) == {INVENTORY: -8.0, SHRINK: 8.0}
    served = client.get(f'/wcapi/workorder/{wo.pk}/').json()
    assert '"adjustment": {' in json.dumps(served)
