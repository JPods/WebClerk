"""A report run from a record's page is told which of the record's fields it sends (Export vCard, reports 460, 461).

The steps: any employee opens a contact, presses Report ▾, EXPORTS, Export vCard. The answer was "Error: contact_id
required". The report says what to send in config.params_from_record ({contact_id: id}); that is a map with open
keys, and an open map's keys are leaves of no role until they are named (field_leaves.OPEN_MAP_KEYS), so
GET /wcapi/report/ left the map out for everyone, the owner too, and the page had nothing to send. The same cause as
defect 3 of browser pass m21, cured there for the reports that act on a selection. The keys the shipped reports use
are now named, and migration core 0132 adds them to the stored access sets.
"""
import importlib
import json
from pathlib import Path

import pytest

from apps.core.models import Contact, Report, Setting
from apps.core.services import access, field_leaves
from apps.core.services.field_leaves import model_leaves
from tests.command_roles import login, shipped_access  # noqa: F401

pytestmark = pytest.mark.django_db
BACKEND = Path(__file__).resolve().parents[1]
LEAVES = ['config.params_from_record.contact_id', 'config.params_from_record.ids']


def _shipped(bundle='init-bundle.json'):
    return json.loads((BACKEND / bundle).read_text())


def _report(ida):
    row = next(r for r in _shipped()['reports'] if r['ida'] == ida)
    return Report.objects.create(security_level=1, **{k: row[k] for k in (
        'name', 'description', 'target_model', 'output_type', 'category', 'config', 'editor_type')})


def test_every_key_a_shipped_report_sends_is_a_named_leaf():
    used = {key for bundle in ('init-bundle.json', 'demo-bundle.json') for r in _shipped(bundle).get('reports', [])
            for key in ((r.get('config') or {}).get('params_from_record') or {})}
    assert used == set(field_leaves.OPEN_MAP_KEYS['config.params_from_record'])
    assert set(LEAVES) <= set(model_leaves('report')['leaves'])


@pytest.mark.parametrize('bundle', ['init-bundle.json', 'settings-bundle.json'])
def test_the_shipped_report_definition_lists_them(bundle):
    definition = next(s for s in _shipped(bundle)['settings'] if s.get('purpose') == 'wc:model' and s.get('parent_model') == 'report')
    assert set(LEAVES) <= set(definition['config']['access']['sets']['all'])


@pytest.mark.parametrize('role', ['sales', 'accounting', 'admin'])
def test_export_vcard_from_a_contacts_page(shipped_access, role):  # noqa: F811
    report = _report('460')
    person = Contact.objects.create(name_first='Vera', name_last='Card', email='vera@customer.test', security_level=1)
    _me, client = login(role)

    read = client.get(f'/wcapi/report/{report.pk}/')
    assert read.status_code == 200, read.content
    config = read.json()['data']['record']['config']
    assert config['params_from_record'] == {'contact_id': 'id'}            # what the page reads (DetailToolbar.tsx)
    listed = client.get('/wcapi/report/', {'target_model': 'contact', 'limit': 50}).json()['data']['results']
    assert [r['config'].get('params_from_record') for r in listed if r['id'] == report.pk] == [{'contact_id': 'id'}]

    record = client.get(f'/wcapi/contact/{person.pk}/').json()['data']['record']
    params = {key: record[field] for key, field in config['params_from_record'].items()}      # as the page builds them
    answer = client.post('/wcapi/_manage/', {'action': config['action'], 'params': params}, format='json')

    assert answer.status_code == 200, answer.content
    assert 'error' not in answer.json()['data'] and 'Vera' in answer.json()['data']['vcard']


def test_the_migration_adds_the_leaves_to_a_stored_set_once(shipped_access):  # noqa: F811
    migration = importlib.import_module('apps.core.migrations.0132_a_reports_record_parameters_are_read')
    from django.apps import apps
    setting = Setting.objects.get(purpose='wc:model', parent_model='report')
    sets = setting.config['access']['sets']
    setting.config = {**setting.config, 'access': {**setting.config['access'], 'sets': {
        **sets, 'all': [leaf for leaf in sets['all'] if leaf not in LEAVES]}}}          # as an installation has it today
    Setting.objects.filter(pk=setting.pk).update(config=setting.config)

    migration.forward(apps, None)
    once = Setting.objects.get(pk=setting.pk).config
    migration.forward(apps, None)

    assert set(LEAVES) <= set(once['access']['sets']['all'])
    assert Setting.objects.get(pk=setting.pk).config == once                               # a second run changes nothing
    assert once['access']['roles'] == setting.config['access']['roles']                    # no role's block is touched
    access.clear_cache()
