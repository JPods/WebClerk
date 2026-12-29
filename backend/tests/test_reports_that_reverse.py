"""Return to Bill of Materials and Reverse Workorder: reports that make open negative workorders (Bill, Q843, Q846)."""
import importlib
import json
from pathlib import Path

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import GlJournal
from apps.core.models import Contact, Pending
from apps.transactions.models import WorkOrder, WorkOrderLine
from tests.test_a_negative_workorder_reverses_a_workorder import START, _built, _clean, _done, _gl, _negative, _run, _stock, bike  # noqa: F401
from tests.test_workorder_build import _bom, _item, _q, _wo

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]
IDAS = {'return_to_bom': 'RPT-ITEM-RETURN-BOM', 'reverse_workorder': 'RPT-WORKORDER-REVERSE'}


@pytest.fixture
def ann():
    return Contact.objects.create(email='ann@staff.test', role='admin', is_staff=True, name_first='Ann')


def _send(person, action, **params):
    client = APIClient()
    client.force_authenticate(user=person)
    return client.post('/wcapi/_manage/', {'action': action, 'params': params}, format='json')


def _answer(person, action, **params):
    response = _send(person, action, **params)
    assert response.status_code == 200, response.content
    return response.json()['data']


def _lines(workorder_id):
    return sorted((l.line_type, l.item_fk_id, l.quantity['active']) for l in WorkOrderLine.objects.filter(workorder_id=workorder_id))


def test_items_go_back_to_their_bill_of_materials_on_open_workorders(ann, bike):  # noqa: F811
    _built(bike['bike'])
    jig = _item('Jig', stock='4', cost='3')
    _bom(jig, bike['seat'], '1', per_batch=True)
    held, moves = _stock(bike), Pending.objects.filter(changes__has_key='on_hand').count()
    answer = _answer(ann, 'return_to_bom', ids=[bike['bike'].pk, jig.pk], quantity='3, 2')
    first, second = answer['made']
    assert answer['refused'] == [] and answer['message'].startswith('2 workorders made and left open.')
    # per bike 2 wheels, 1 seat, 0.5 h; the jig's seat is one a batch, whatever the quantity
    assert _lines(first['workorder_id']) == sorted([('build', bike['bike'].pk, -3), ('consume', bike['wheel'].pk, 6),
                                                    ('consume', bike['seat'].pk, 3), ('consume', bike['labor'].pk, 1.5)])
    assert _lines(second['workorder_id']) == sorted([('build', jig.pk, -2), ('consume', bike['seat'].pk, 1)])
    # open, naming no original; nothing moved
    wo = WorkOrder.objects.get(pk=first['workorder_id'])
    assert wo.status != 'complete' and not wo.parent_id and not wo.dt_journaled
    assert {k: v[:2] for k, v in _stock(bike).items()} == {k: v[:2] for k, v in held.items()}
    assert Pending.objects.filter(changes__has_key='on_hand').count() == moves
    # a person corrects it by hand, then completes it: 1 wheel was broken
    line = wo.lines.get(item_fk_id=bike['wheel'].pk)
    client = APIClient()
    client.force_authenticate(user=ann)
    assert client.put(f'/wcapi/workorder/{wo.pk}/', {'lines': [{'id': line.pk, '_dirty': True, 'quantity': {'active': 5}}]}, format='json').status_code == 200
    said = _run('complete', wo)['messages']
    assert 'Returns 5 WHEEL' in said[-1] and _q(bike['bike']) == 7 and _q(bike['wheel']) == held['wheel'][0] + 5


def test_what_cannot_be_returned_says_why_and_stops_no_other(ann, bike):  # noqa: F811
    _built(bike['bike'], 4)
    empty = _item('Empty')
    _bom(empty, bike['seat'], '1')
    answer = _answer(ann, 'return_to_bom', ids=[bike['wheel'].pk, empty.pk, 999999, bike['bike'].pk], quantity=10)
    assert [r['code'] for r in answer['refused']] == ['no_bill_of_materials', 'made_units_gone', 'not_found']
    assert 'WHEEL: it has no bill of materials' in answer['refused'][0]['message'] and 'none on hand' in answer['refused'][1]['message']
    made, = answer['made']
    assert 'Asked 10, 4 on hand; 6 not taken back.' in made['message']
    assert ('build', bike['bike'].pk, -4) in _lines(made['workorder_id']) and WorkOrder.objects.count() == 2


@pytest.mark.parametrize('quantity, said', [(None, 'how many'), ('', 'how many'), (0, 'above 0'), ('-1', 'above 0'), ('two', 'above 0'), (True, 'above 0'),
                                            ('NaN', 'above 0'), ('1, 2, 3', '2 items are selected and 3 quantities')])
def test_the_quantity_is_asked_and_never_assumed(ann, bike, quantity, said):  # noqa: F811
    answer = _send(ann, 'return_to_bom', ids=[bike['bike'].pk, bike['seat'].pk], quantity=quantity)
    assert answer.status_code == 400 and said in answer.content.decode() and not WorkOrder.objects.exists()


def test_a_workorder_is_reversed_by_an_open_one_that_names_it(ann, bike):  # noqa: F811
    wo = _built(bike['bike'])
    part, line = _negative(bike['bike'], -4, of=wo)
    _done(part, line)
    held = _stock(bike)
    made, = _answer(ann, 'reverse_workorder', ids=wo.pk)['made']                 # as the record's own Reports menu sends it
    back = WorkOrder.objects.get(pk=made['workorder_id'])
    assert (back.parent_model, back.parent_id) == ('workorder', wo.pk) and back.status != 'complete'
    assert _lines(back.pk) == sorted([('build', bike['bike'].pk, -6), ('consume', bike['wheel'].pk, 12),
                                      ('consume', bike['seat'].pk, 6), ('consume', bike['labor'].pk, 3)])
    assert {k: v[:2] for k, v in _stock(bike).items()} == {k: v[:2] for k, v in held.items()}
    again, = _answer(ann, 'reverse_workorder', ids=[wo.pk])['refused']
    assert again['code'] == 'reversal_open' and back.ida in again['message']
    _run('complete', back)
    _run('journalize', back)
    assert _stock(bike) == START and _gl(wo, part, back) == {}
    _clean()
    full, = _answer(ann, 'reverse_workorder', ids=[wo.pk])['refused']
    assert full['code'] == 'more_than_made' and 'already reversed' in full['message']


def test_a_workorder_that_cannot_be_reversed_says_why(ann, bike):  # noqa: F811
    planned, _ = _wo(bike['bike'], 2)
    count = WorkOrder.objects.create(kind='count')
    good = _built(bike['bike'], 3)
    WorkOrder.objects.filter(pk=good.pk).update(parent_model='', parent_id=None)
    back, line = _negative(bike['bike'], -1, of=good)
    _done(back, line)
    used, _ = _wo(_item('Tandem'), 1)
    WorkOrderLine.objects.create(workorder=used, line_type='consume', item={'item_id': bike['bike'].pk}, item_fk_id=bike['bike'].pk, quantity={'active': 1})
    _run('complete', used)
    answer = _answer(ann, 'reverse_workorder', ids=[planned.pk, count.pk, back.pk, good.pk])
    assert [r['code'] for r in answer['refused']] == ['reverses_nothing', 'not_a_build', 'reverses_nothing']
    assert 'never completed' in answer['refused'][0]['message']
    assert 'Asked 2, 1 on hand; 1 not taken back.' in answer['made'][0]['message']


@pytest.mark.parametrize('role', ['customer', 'rep', 'agent'])
@pytest.mark.parametrize('action', IDAS)
def test_a_role_that_is_no_employee_is_refused(ann, bike, role, action):  # noqa: F811
    person = Contact.objects.create(email=f'{role}@person.test', role=role, is_staff=True)
    assert _send(person, action, ids=[bike['bike'].pk], quantity=1).status_code == 403 and not WorkOrder.objects.exists()


def test_an_employee_who_may_not_make_workorders_is_refused(bike):  # noqa: F811
    from tests.test_manage_writes_through_the_door import _grant
    wo = _built(bike['bike'])
    _grant('workorder', 'warehouse', {'view': ['id', 'ida', 'status'], 'edit': [], 'scope': {}})
    person = Contact.objects.create(email='wh@staff.test', role='warehouse', is_staff=True)
    answer = _answer(person, 'reverse_workorder', ids=[wo.pk])
    assert answer['made'] == [] and answer['refused'][0]['code'] and WorkOrder.objects.count() == 1


# ── shipped, and added to an installation ──

def _shipped(bundle, ida):
    data = json.loads((Path(__file__).resolve().parents[1] / bundle).read_text())
    return next(r for r in (data['reports'] if 'reports' in data else data['data']['core.Report']) if r['ida'] == ida)


@pytest.mark.parametrize('bundle', ['init-bundle.json', 'demo-bundle.json'])
@pytest.mark.parametrize('action', IDAS)
def test_both_ship_and_ask_first(bundle, action):
    from apps.core.models.report_pydantic import ReportConfig
    from apps.core.views.manage_view import _ACTION_ROLES
    row = _shipped(bundle, IDAS[action])
    config = ReportConfig(**row['config'])
    assert config.action == action and action in _ACTION_ROLES and config.params_from_record == {'ids': 'id'}
    assert row['target_model'] == {'return_to_bom': 'item', 'reverse_workorder': 'workorder'}[action]
    assert (config.confirm or config.ask['quantity']).startswith('Make an open negative workorder')


def test_the_migration_adds_them_once_and_leaves_a_companys_own():
    from django.apps import apps
    from apps.core.models import Report
    run_it = lambda: importlib.import_module('apps.core.migrations.0129_reversal_reports_for_an_installation').forward(apps, None)  # noqa: E731
    Report.objects.all().delete()
    run_it()
    assert not Report.objects.exists()                                           # a new database gets them from the package
    Report.objects.create(ida=IDAS['return_to_bom'], name='Our own', target_model='item')
    run_it()
    run_it()
    assert Report.objects.count() == 2 and Report.objects.get(ida=IDAS['return_to_bom']).name == 'Our own'
    row, ships = Report.objects.get(ida=IDAS['reverse_workorder']), _shipped('init-bundle.json', IDAS['reverse_workorder'])
    same = [k for k in ships if k not in ('uuid', 'refs', 'metadata', 'prefs')]
    assert {k: getattr(row, k) for k in same} == {k: ships[k] for k in same} and str(row.uuid) == ships['uuid']


def test_no_entry_and_no_move_is_made_by_a_report(ann, bike):  # noqa: F811
    wo = _built(bike['bike'])
    rows = GlJournal.objects.count()
    _answer(ann, 'reverse_workorder', ids=[wo.pk])
    _answer(ann, 'return_to_bom', ids=[bike['bike'].pk], quantity='1')
    assert GlJournal.objects.count() == rows and _q(bike['bike']) == 10
