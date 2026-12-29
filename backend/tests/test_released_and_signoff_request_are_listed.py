"""The statuses the posting messages name can be chosen (Bill, Q832: "yes"): released on a workorder, signoff-request on an
invoice, a cash record, a receipt and a workorder."""
import copy
import json
from importlib import import_module

import pytest

from apps.core.models import Setting
from apps.core.services import definition
from apps.core.services.save import save_record
from apps.transactions.services import journal_blocks
from tests.test_what_keeps_a_document_out_of_the_gl import BACKEND, _document, _post, admin  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]
BUNDLES = ('init-bundle.json', 'demo-bundle.json', 'settings-bundle.json', '../settings-bundle.json')


def _definitions(name):
    return {s['parent_model']: s for s in json.loads((BACKEND / name).read_text())['settings']
            if s.get('purpose') == 'wc:model' and s.get('parent_model') in journal_blocks.KINDS}


def _install(shipped):
    Setting.objects.filter(purpose='wc:model', parent_model=shipped['parent_model']).delete()
    return Setting.authorized_create(name=shipped['name'], parent_model=shipped['parent_model'], purpose='wc:model',
                                     scope='system', config=copy.deepcopy(shipped['config']))


@pytest.mark.parametrize('name', BUNDLES)
def test_each_shipped_list_holds_them_once(name):
    found = _definitions(name)
    assert set(found) == set(journal_blocks.KINDS)
    for kind, setting in found.items():
        listed = [o['value'] for o in setting['config']['selectlists']['status']]
        assert (listed.count('released'), listed.count('signoff-request')) == (1, 1), kind


@pytest.mark.parametrize('held', ['signoff-request', 'no-journal'])
def test_a_person_holds_a_workorder_and_lets_it_go_on_the_shipped_list(admin, held):  # noqa: F811
    _install(_definitions('init-bundle.json')['workorder'])
    definition.clear()
    try:
        wo = _document('workorder', 'active')
        for status in (held, 'released'):       # each was refused, or asked about, as a word the list did not have
            save_record(admin, {'id': wo.pk, 'status': status}, model_key='workorder')
        wo.refresh_from_db()
        assert _post(admin, 'workorder', wo)['created'] and wo.status == 'released'
    finally:
        definition.clear()


@pytest.mark.parametrize('status, after', [('', 'released'), ('new', 'released'), ('draft', 'released'), ('planned', 'released'),
                                           ('active', 'active'), ('complete', 'complete')])
def test_posting_releases_a_workorder_not_released_yet(admin, status, after):  # noqa: F811
    wo = _document('workorder', status)
    assert _post(admin, 'workorder', wo)['created'] and wo.dt_journaled and wo.status == after


def test_an_installed_list_gains_them_once_and_keeps_its_own():
    from django.apps import apps
    migration = import_module('apps.transactions.migrations.0093_released_and_signoff_request_are_listed')
    ours = [{'label': 'Ours', 'value': 'ours'}, {'label': 'Let go', 'value': 'released'}]
    order = _install({'name': 'o', 'parent_model': 'order', 'config': {'selectlists': {'status': ours}}})
    work = _install({'name': 'w', 'parent_model': 'workorder', 'config': {'selectlists': {'status': ours[:1]}, 'behaviors': {
        'status': {'options': ['ours']}}, 'mine': 1}})
    bill = _install({'name': 'i', 'parent_model': 'invoice', 'config': {'selectlists': {'status': ours}}})
    cash = _install({'name': 'c', 'parent_model': 'cash', 'config': {'selectlists': {'status': []}}})
    signoff, released = ({'label': v, 'value': v} for v in ('signoff-request', 'released'))
    for _ in range(2):
        migration.add(apps, None)
        for row in (order, work, bill, cash):
            row.refresh_from_db()
        assert work.config['selectlists']['status'] == [ours[0], released, signoff] and work.config['mine'] == 1
        assert work.config['behaviors']['status']['options'] == ['ours', 'released', 'signoff-request']
        assert bill.config['selectlists']['status'] == [*ours, signoff]
        assert order.config['selectlists']['status'] == ours and cash.config['selectlists']['status'] == []


def test_the_setup_command_lists_them_too():
    from django.core.management import call_command
    call_command('seed_status_guards', '--force')
    for kind in ('invoice', 'cash', 'workorder'):          # the command writes no receipt list
        guards = Setting.objects.get(parent_model=kind, purpose='wc:schema_map', is_active=True).config
        listed = [o['value'] for o in guards['statuses']]
        assert (listed.count('released'), listed.count('signoff-request')) == (1, 1), kind
