"""An installed database gains canceled on the five status lists that lacked it (transactions 0095), from the state
the packages shipped before adcc7ceb, and keeps everything a company made of its lists."""
import copy
import json
import subprocess
from importlib import import_module
from pathlib import Path

import pytest
from django.apps import apps

from apps.core.models import Setting
from apps.core.services import definition, select_lists

pytestmark = pytest.mark.django_db
BACKEND = Path(__file__).resolve().parents[1]
PREVIOUS = '476d3ff9'           # the commit before the packages gained canceled and lost the second list
migration = import_module('apps.transactions.migrations.0095_canceled_is_listed')


def _install(model, config, name=None):
    Setting.objects.filter(purpose='wc:model', parent_model=model).delete()
    return Setting.authorized_create(name=name or f'{model} definition', parent_model=model, purpose='wc:model',
                                     scope='system', config=copy.deepcopy(config))


def _values(options):
    return [o['value'] if isinstance(o, dict) else o for o in options]


@pytest.fixture(scope='module')
def previous():
    """The five definitions as an installation made before this change holds them."""
    shown = subprocess.run(['git', 'show', f'{PREVIOUS}:backend/init-bundle.json'], cwd=BACKEND, capture_output=True)
    if shown.returncode:
        pytest.skip(f'no git history here to read the package at {PREVIOUS}')
    return {s['parent_model']: s for s in json.loads(shown.stdout)['settings']
            if s.get('purpose') == 'wc:model' and s.get('parent_model') in (*migration.MODELS, 'order', 'workorder')}


def test_a_database_at_the_previous_state_gains_canceled_once_on_each_of_the_five(previous):
    rows = {model: _install(model, s['config'], s['name']) for model, s in previous.items()}
    before = {model: copy.deepcopy(row.config) for model, row in rows.items()}
    lacking = [m for m in migration.MODELS if 'canceled' not in _values(before[m]['selectlists']['status'])]
    assert lacking == list(migration.MODELS), 'the previous state is the one the migration is for'
    for _ in range(2):                                              # a second run adds nothing
        migration.add(apps, None)
        for model, row in rows.items():
            row.refresh_from_db()
            was, now = before[model], row.config
            if model not in migration.MODELS:
                assert now == was, model                            # an order and a workorder had it
                continue
            for have, had in ((now['selectlists']['status'], was['selectlists']['status']),
                              (now['behaviors']['status']['options'], was['behaviors']['status']['options'])):
                assert have[:-1] == had or have == had, model       # all that was there, in its order, labels kept
                assert _values(have).count('canceled') == 1, model
            assert now['selectlists']['status'][-1] == {'label': 'canceled', 'value': 'canceled'}, model
            rest = copy.deepcopy(now)
            rest['selectlists']['status'], rest['behaviors']['status']['options'] = (
                was['selectlists']['status'], was['behaviors']['status']['options'])
            assert rest == was, f'{model}: nothing else in the definition changed'
    definition.clear()
    try:
        for model in migration.MODELS:
            assert select_lists.unlisted(model, {'status': 'canceled'}) == {}, model
    finally:
        definition.clear()


def test_a_list_a_company_changed_keeps_its_values_order_and_labels():
    ours = [{'label': 'Ours', 'value': 'ours'}, {'label': 'Killed', 'value': 'void'}]
    named = [{'label': 'Called off', 'value': 'canceled'}, {'label': 'Ours', 'value': 'ours'}]
    invoice = _install('invoice', {'selectlists': {'status': ours}, 'behaviors': {'status': {'options': ['ours']}}, 'mine': 1})
    quote = _install('quote', {'selectlists': {'status': named}})                  # has it, under its own label
    cash = _install('cash', {'selectlists': {'status': []}, 'behaviors': {'status': {'type': 'select'}}})   # takes any status
    receipt = _install('receipt', {'behaviors': 'not a dict'})
    purchase = _install('purchase', {'selectlists': {'status': ['ours']}})         # a list of plain words
    order = _install('order', {'selectlists': {'status': ours}})                   # not one of the five
    canceled = {'label': 'canceled', 'value': 'canceled'}
    for _ in range(2):
        migration.add(apps, None)
        for row in (invoice, quote, cash, receipt, purchase, order):
            row.refresh_from_db()
        assert invoice.config == {'selectlists': {'status': [*ours, canceled]},
                                  'behaviors': {'status': {'options': ['ours', 'canceled']}}, 'mine': 1}
        assert quote.config == {'selectlists': {'status': named}}
        assert cash.config == {'selectlists': {'status': []}, 'behaviors': {'status': {'type': 'select'}}}
        assert receipt.config == {'behaviors': 'not a dict'}
        assert purchase.config == {'selectlists': {'status': ['ours', 'canceled']}}
        assert order.config == {'selectlists': {'status': ours}}


def test_a_database_made_from_the_package_of_today_is_left_as_it_is():
    shipped = {s['parent_model']: s for s in json.loads((BACKEND / 'init-bundle.json').read_text())['settings']
               if s.get('purpose') == 'wc:model' and s.get('parent_model') in migration.MODELS}
    rows = {model: _install(model, s['config'], s['name']) for model, s in shipped.items()}
    migration.add(apps, None)
    for model, row in rows.items():
        row.refresh_from_db()
        assert row.config == shipped[model]['config'], model


def test_the_older_copy_is_read_where_a_definition_has_no_list_so_it_is_not_removed():
    """Why 0095 leaves behaviors.status.options on an installed database: the screens' one reader
    (frontend/src/utils/fieldBehaviorsOf.ts) lays selectlists over a behavior only when the list has entries, so a
    definition with no selectlists.status shows the behavior's own options."""
    reader = (BACKEND.parent / 'frontend/src/utils/fieldBehaviorsOf.ts').read_text()
    assert 'Array.isArray(opts) && opts.length > 0' in reader and '...((config && config.behaviors) || {})' in reader
    assert 'del ' not in Path(migration.__file__).read_text() and '.pop(' not in Path(migration.__file__).read_text()
