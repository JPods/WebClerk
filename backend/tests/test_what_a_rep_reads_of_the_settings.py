"""A rep sells for us from outside. With installed Settings readable by employees, a rep read all of them whole:
the minimum margin, the commission tiers, the GL map, the security policy (review of 2026-12-26, 4)."""
import importlib
import json

import pytest
from django.core.management import call_command
from django.test import Client

from apps.core.models import Contact, Setting
from apps.core.services import access
from tests.shipped_reports import BACKEND
from tests.utils import sign_in

FILES = ('init-bundle.json', 'settings-bundle.json', 'demo-bundle.json', '../settings-bundle.json')
COGS = '5000-cost_of_goods_sold'
SECRETS = {'pricing': {'minimum_margin': 0.3177}, 'commission': {'tiers': [{'rate': 0.0917}]},
           'gl_defaults': {'cogs': COGS}}


@pytest.fixture
def installed(db):
    Setting.objects.filter(purpose__in=('wc:model', 'wc:company_profile')).delete()    # conftest's own
    call_command('seed_freshstart')
    call_command('unpack_init_bundle')
    profile = Setting.objects.get(purpose='wc:company_profile')
    profile.config = {**profile.config, **SECRETS, 'defaults': {'formatting': {'currency': 'CAD'}}}
    profile.prefs = {**(profile.prefs or {}), 'commissions': {'floor': 0.0917}}
    profile.save()
    access.clear_cache()
    return profile


def _login(role):
    return sign_in(Client(), Contact.objects.create(email=f'{role}@install.fake', role=role, is_active=True))


def _rows(client, **params):
    answer = client.get('/wcapi/setting/', params)
    assert answer.status_code == 200, answer.content
    data = answer.json()['data']
    return data.get('results') or data.get('records') or [], answer.content.decode()


def test_a_reps_forms_and_lists_open(installed):
    rep = _login('rep')
    for model in ('order', 'customer', 'item'):
        rows, _ = _rows(rep, purpose='wc:model', parent_model=model, limit=1)
        assert rows[0]['config']['layout'] and 'access' not in rows[0]['config'], model
        assert rep.get(f'/wcapi/{model}/?limit=5').status_code == 200
    profile, _ = _rows(rep, purpose='wc:company_profile', limit=1)
    assert profile[0]['config']['defaults'] == {'formatting': {'currency': 'CAD'}}
    assert profile[0]['config']['company'] == installed.config['company']


def test_no_company_figure_reaches_a_rep(installed):
    rep = _login('rep')
    shown = []
    for page in range(1, 5):
        rows, text = _rows(rep, limit=100, page=page)
        shown += rows
        assert not any(secret in text for secret in ('0.3177', '0.0917', '"gl_defaults"')), page
    assert not [row['id'] for row in shown if 'access' in (row.get('config') or {})]
    assert {'wc:model', 'wc:company_profile', 'wc:ui'} <= {row['purpose'] for row in shown} <= set(access.REP_SETTINGS)
    one = rep.get(f'/wcapi/setting/{installed.pk}/')
    assert one.status_code == 200 and set(one.json()['data']['record']['config']) <= {
        'defaults', 'company', 'logos', 'print_defaults'}
    assert 'prefs' not in one.json()['data']['record']
    policy = Setting.objects.get(purpose='wc:security')
    assert not (rep.get(f'/wcapi/setting/{policy.pk}/').json().get('data') or {}).get('record')


@pytest.mark.parametrize('params', [
    {'config__pricing__minimum_margin': 0.3177}, {'config__pricing__minimum_margin__gt': 0.1},
    {'config__gl_defaults__cogs': COGS}, {'prefs__commissions__floor': 0.0917},
    {'config__access__has_key': 'roles'}, {'ordering': 'config__pricing__minimum_margin'},
    {'purpose': 'wc:security'}])
def test_what_is_hidden_is_not_found_by_asking(installed, params):
    answer = _login('rep').get('/wcapi/setting/', params)
    if answer.status_code == 200:
        data = answer.json()['data']
        assert (data.get('results') or data.get('records') or []) == [], params
    else:
        assert answer.status_code in (400, 403), answer.content


def test_employees_and_alice_read_as_before_and_portal_roles_read_none(installed):
    for role in ('sales', 'agent'):
        rows, text = _rows(_login(role), purpose='wc:company_profile', limit=1)
        assert '0.3177' in text and rows[0]['config']['gl_defaults'], role
    for role in ('customer', 'vendor'):
        answer = _login(role).get('/wcapi/setting/')
        assert not (answer.json().get('data') or {}).get('results'), role


@pytest.mark.parametrize('name', FILES)
def test_every_shipped_file_carries_the_reps_block(name):
    [row] = [s for s in json.loads((BACKEND / name).read_text())['settings']
             if s['purpose'] == 'wc:model' and s['parent_model'] == 'setting'] or [None]
    assert row['config']['access']['roles']['rep'] == access.REP_SETTING_BLOCK


def test_the_migration_adds_it_and_leaves_a_companys_own_block():
    frozen = importlib.import_module('apps.core.migrations.0112_rep_reads_named_settings')
    added, block = frozen.with_the_block, frozen.BLOCK
    # The block that ships today is 0112's less the purpose 0125 retired (Q802).
    named = [p for p in block['scope']['purpose__in'] if p != 'wc:workbench_fields']
    assert {**block, 'scope': {'purpose__in': named}} == access.REP_SETTING_BLOCK
    assert added({'access': {'roles': {'admin': {}}}})['access']['roles']['rep'] == block
    # An older shipped block named no scope, which grants no row at all.
    assert added({'access': {'roles': {'rep': {'view': ['id'], 'edit': []}}}})['access']['roles']['rep'] == block
    own = {'access': {'roles': {'rep': {'view': ['id'], 'scope': {'purpose': 'wc:model'}}}}}
    assert added(own) == own
    done = added({'access': {'roles': {}}})
    assert added(done) == done
    assert added({}) == {}
