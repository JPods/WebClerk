"""A forced seed of a model definition keeps what the company decided (2026-12-20): on wc_demo,
`seed_model_definitions --model action --force` had left the employee roles without actions."""
import copy
import json
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import CommandError, call_command

from apps.core.models import Setting
from apps.core.services import access

pytestmark = pytest.mark.django_db
BUNDLE = Path(__file__).resolve().parents[1] / 'settings-bundle.json'
EMPLOYEES = ('accounting', 'sales', 'production', 'warehouse', 'support')


def _shipped(model):
    return next(s['config'] for s in json.loads(BUNDLE.read_text())['settings']
                if s.get('purpose') == 'wc:model' and s['parent_model'] == model)


def _definition(model, config):
    """The model's stored definition, holding this config."""
    setting = Setting.objects.filter(purpose='wc:model', parent_model=model).first()
    if setting is None:
        setting = Setting(purpose='wc:model', parent_model=model, ida=f'wc-model-{model}', name=model)
    setting.config = copy.deepcopy(config)
    setting.save()
    access.clear_cache()
    return setting


def _seed(model):
    call_command('seed_model_definitions', model=model, force=True, yes=True, stdout=StringIO())


@pytest.fixture
def decided(chart_of_accounts):
    """action and contact as a company has them: the shipped roles, publish and help, its own
    currency and panels; and one leaf short, one behavior short."""
    made = {}
    for model in ('action', 'contact'):
        config = _shipped(model)
        lost = config['access']['sets']['all'].pop()
        for held in config['access']['sets'].values():       # what a rep edits is a copy of 'all'
            held[:] = [leaf for leaf in held if leaf != lost]
        config['defaults'] = {**config['defaults'], 'formatting': {'currency': 'CAD'}}
        config['enrichment'] = {'panels': ['theirs']}
        del config['behaviors']['status']
        setting = _definition(model, config)
        made[model] = (setting, copy.deepcopy(setting.config), lost)
    return made


def _assert_kept(setting, before, lost):
    setting.refresh_from_db()
    after = setting.config
    assert set(EMPLOYEES) | {'rep'} <= set(after['access']['roles'])
    assert after['access']['roles'] == before['access']['roles']
    assert after['access']['publish'] == before['access']['publish'] and after['help'] == before['help']
    sets, held = after['access']['sets'], before['access']['sets']
    assert lost in sets['all'] and set(held['all']) < set(sets['all'])
    grows = {k for k in held if access.rules_own_set(k) == 'all'}     # the rule's own copies grow with 'all' (Q706)
    assert all(lost in sets[k] and set(held[k]) < set(sets[k]) for k in grows)
    assert {k: v for k, v in sets.items() if k not in grows | {'all'}} == {
        k: v for k, v in held.items() if k not in grows | {'all'}}
    for name in ('comments.notes', 'comments.partner', 'comments.process', 'comments.public'):
        assert after['behaviors'][name] == before['behaviors'][name]
    assert after['defaults']['formatting'] == {'currency': 'CAD'} and after['enrichment'] == {'panels': ['theirs']}
    assert after['behaviors']['status'], 'the seed did run: it rebuilt what it builds'


@pytest.mark.parametrize('model', ['action', 'contact'])
def test_a_forced_seed_keeps_access_publish_and_help_and_adds_a_missing_leaf(decided, model):
    _seed(model)
    _assert_kept(*decided[model])


@pytest.mark.parametrize('args', [['--force'], ['--model', 'action', '--force']])
def test_the_admin_tools_tick_box_keeps_them_too(decided, django_user_model, args):
    """As AdminTools.tsx sends it; with no model named it is every model, and nobody is at the
    server's terminal to type yes."""
    from rest_framework.test import APIClient
    from apps.core.models import Report
    Report.objects.create(ida='admin-tool-seed-model-definitions', name='Seed Model Definitions', target_model='setting',
                          category='utility', role_required='admin', config={'command': 'seed_model_definitions'})
    client = APIClient()
    client.force_authenticate(user=django_user_model.objects.create_user(
        email='admin@example.fake', password=None, role='admin', is_staff=True, is_superuser=True, security_level=1))
    r = client.post('/wcapi/_manage/', {'action': 'run_admin_tool',
                                        'params': {'command': 'seed_model_definitions', 'args': args}}, format='json')
    assert r.status_code == 200 and '0 errors' in str(r.json()), r.content
    _assert_kept(*decided['action'])
    if args == ['--force']:
        _assert_kept(*decided['contact'])


@pytest.mark.usefixtures('chart_of_accounts')
def test_a_forced_seed_keeps_the_company_s_defaults_and_adds_only_those_it_lacks():
    """L8b-046: the seed laid the shipped terms, price level, lead days and switches over the company's,
    and every new document then started with them."""
    call_command('seed_terms', stdout=StringIO())
    config = _shipped('order')
    config['selectlists'].setdefault('price_level', []).append({'value': 'zz-theirs', 'label': 'theirs'})
    config['defaults'] = {'fields': {'price_level': 'zz-theirs', 'dt_needed_days': 3, 'source_name': 'referral'},
                          'formatting': {'currency': 'CAD'}, 'features': {'line_contacts': True}}
    setting = _definition('order', config)
    _seed('order')
    setting.refresh_from_db()
    now = setting.config['defaults']
    assert {k: now['fields'][k] for k in ('price_level', 'dt_needed_days', 'source_name')} == {
        'price_level': 'zz-theirs', 'dt_needed_days': 3, 'source_name': 'referral'}
    assert now['fields']['terms'] == 'N30', 'a shipped default the block lacks is added'
    assert now['features'] == {'line_contacts': True} and now['formatting'] == {'currency': 'CAD'}


def test_a_forced_freshstart_keeps_them_too(decided, demo_data):
    """The whole sequence, as it is run; forced, it writes the terms again, which is for demo data only (Q569)."""
    out = StringIO()
    call_command('seed_freshstart', force=True, stdout=out)
    assert 'seed_model_definitions failed' not in out.getvalue()
    for model in decided:
        _assert_kept(*decided[model])


def test_access_the_model_no_longer_fits_is_named_and_the_command_fails(decided):
    setting, _, _ = decided['action']
    setting.config['access']['roles']['sales']['view'] = ['no_such_leaf']
    Setting.objects.filter(pk=setting.pk).update(config=setting.config)     # past the save's own check
    err = StringIO()
    with pytest.raises(CommandError):
        call_command('seed_model_definitions', model='action', force=True, yes=True, stdout=StringIO(), stderr=err)
    assert 'no_such_leaf' in err.getvalue()


def test_a_stub_with_no_access_takes_the_default():
    setting = _definition('action', {'layout': {}})
    _seed('action')
    setting.refresh_from_db()
    assert setting.config['access'] == access.default_access('action')


@pytest.mark.parametrize('command, options', [('grow_access_leaves', {'apply': True}),
                                              ('seed_model_definitions', {'force': True, 'yes': True})])
def test_a_set_the_company_named_gains_nothing_and_is_named(chart_of_accounts, command, options):
    """Q706 (Bill, "yes"): a leaf the model gained goes to 'all' and to the copies the rule narrowed
    from it; all_less_private is the company's own."""
    config = _shipped('item')
    sets = config['access']['sets']
    sets['all'].remove('cost.log')
    sets.update(all_less_private=['id'], all_less_margin=['id'], all_less_cost=['id'])
    setting = _definition('item', config)
    held = set(sets['all'])

    def run():
        out = StringIO()
        call_command(command, model='item', stdout=out, **options)
        setting.refresh_from_db()
        return out.getvalue(), setting.config['access']['sets']

    said, now = run()
    assert now['all_less_private'] == ['id']
    assert 'cost.log' in now['all'] and 'cost.log' in now['all_less_margin'] and 'cost.log' not in now['all_less_cost']
    line, = [line for line in said.splitlines() if 'left as the company wrote it' in line]
    gained = len(set(now['all']) - held)
    assert line.startswith('  item: set all_less_private left as the company wrote it, without '
                           f'{gained} {"leaf" if gained == 1 else "leaves"}: '), line
    again, after = run()
    assert after == now and 'left as the company wrote it' not in again


def test_the_line_for_a_set_left_alone_counts_what_it_does_not_name():
    def said(n):
        return access.sets_left_alone('item', {'sets': {'all_less_private': ['id']}}, ['id', *(f'zz.{i}' for i in range(n))])
    assert said(0) == []
    assert said(1) == ['item: set all_less_private left as the company wrote it, without 1 leaf: zz.0']
    assert said(8)[0].endswith('without 8 leaves: ' + ', '.join(f'zz.{i}' for i in range(8)))
    assert said(14)[0].endswith('without 14 leaves: ' + ', '.join(f'zz.{i}' for i in range(8)) + ' …')
