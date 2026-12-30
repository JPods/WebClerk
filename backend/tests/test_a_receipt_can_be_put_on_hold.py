"""A receipt can be put on hold from its screen, and one on hold is not journalized.

Bill, Q873: on-hold holds every kind that posts, and the posting code has refused a receipt at on-hold since. The receipt's
shipped status list did not have the word, so no screen could set it (browser walk 2026-12-30, defect 30: N7 walked
no-journal in its place). It is on the four shipped lists now, and transactions 0097 adds it to an installed one."""
import copy
import json
from importlib import import_module

import pytest

from apps.core.models import Setting
from apps.core.services import definition
from apps.core.services.save import save_record
from tests.test_what_keeps_a_document_out_of_the_gl import BACKEND, _document, _post, _refused, admin  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]
BUNDLES = ('init-bundle.json', 'demo-bundle.json', 'settings-bundle.json', '../settings-bundle.json')


def _shipped(name):
    return next(s for s in json.loads((BACKEND / name).read_text())['settings']
                if s.get('purpose') == 'wc:model' and s.get('parent_model') == 'receipt')


def _install(shipped):
    Setting.objects.filter(purpose='wc:model', parent_model=shipped['parent_model']).delete()
    return Setting.authorized_create(name=shipped['name'], parent_model=shipped['parent_model'], purpose='wc:model',
                                     scope='system', config=copy.deepcopy(shipped['config']))


@pytest.mark.parametrize('name', BUNDLES)
def test_each_shipped_receipt_list_holds_it_once_and_its_two_lists_agree(name):
    config = _shipped(name)['config']
    listed = [o['value'] for o in config['selectlists']['status']]
    assert listed.count('on-hold') == 1
    # The list the screen offers and the list a save is judged by are one list unless the behavior carries its own.
    options = (config.get('behaviors') or {}).get('status', {}).get('options')
    assert options is None or [o['value'] if isinstance(o, dict) else o for o in options] == listed


def test_a_receipt_put_on_hold_on_the_shipped_list_is_not_journalized_until_it_is_let_go(admin):  # noqa: F811
    _install(_shipped('init-bundle.json'))
    definition.clear()
    try:
        receipt = _document('receipt', 'open')
        out = save_record(admin, {'id': receipt.pk, 'status': 'on-hold'}, model_key='receipt')
        receipt.refresh_from_db()
        assert receipt.status == 'on-hold', out
        refused = _refused(admin, 'receipt', receipt)
        assert 'a person put it on hold' in refused.message and 'set its status to released' in refused.message
        save_record(admin, {'id': receipt.pk, 'status': 'released'}, model_key='receipt')
        receipt.refresh_from_db()
        assert _post(admin, 'receipt', receipt)['created'] and receipt.dt_journaled
    finally:
        definition.clear()


def test_an_installed_receipt_list_gains_it_once_and_keeps_its_own():
    from django.apps import apps
    migration = import_module('apps.transactions.migrations.0097_a_receipt_can_be_put_on_hold')
    ours = [{'label': 'Ours', 'value': 'ours'}]
    receipt = _install({'name': 'r', 'parent_model': 'receipt', 'config': {'selectlists': {'status': list(ours)}, 'behaviors': {
        'status': {'options': ['ours']}}, 'mine': 1}})
    has_it = [{'label': 'Held', 'value': 'on-hold'}]
    invoice = _install({'name': 'i', 'parent_model': 'invoice', 'config': {'selectlists': {'status': list(ours)}}})
    for _ in range(2):
        migration.add(apps, None)
        receipt.refresh_from_db(), invoice.refresh_from_db()
        assert receipt.config['selectlists']['status'] == [*ours, {'label': 'on-hold', 'value': 'on-hold'}]
        assert receipt.config['behaviors']['status']['options'] == ['ours', 'on-hold'] and receipt.config['mine'] == 1
        assert invoice.config['selectlists']['status'] == ours
    kept = _install({'name': 'r', 'parent_model': 'receipt', 'config': {'selectlists': {'status': list(has_it)}}})
    empty = Setting.authorized_create(name='r2', parent_model='receipt', purpose='wc:model', scope='system',
                                      config={'selectlists': {'status': []}})
    migration.add(apps, None)
    kept.refresh_from_db(), empty.refresh_from_db()
    assert kept.config['selectlists']['status'] == has_it and empty.config['selectlists']['status'] == []
