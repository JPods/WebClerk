"""The cleanup console (Bill, 2026-12-25, Q640): "Users must confirm each row before changes are made ...
One line per data change with a link to open the record in another browser window." The nightly job proposes;
alice_observation~confirm and ~refuse decide; nothing else writes a decision (ai_assistant/services/data_cleanup.py)."""
import importlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.core.management import call_command
from django.forms.models import model_to_dict
from rest_framework.test import APIClient

from apps.ai_assistant import tasks
from apps.ai_assistant.models.alice import AliceObservation
from apps.ai_assistant.services import data_cleanup
from apps.communications.models.address import Address
from apps.communications.models.phone import Phone
from apps.core import layouts
from apps.core.management.commands.seed_search_presets import SEARCH_PRESETS
from apps.core.models import Contact, Report, Setting
from apps.core.models.log import Log
from apps.core.services import access, definition

BACKEND = Path(__file__).resolve().parents[1]
change = importlib.import_module('apps.core.migrations.0103_cleanup_console')
unusual = importlib.import_module('apps.core.migrations.0099_alice_log_names_the_money')
OLD = {
    'access': {'sets': {'all': ['category', 'config.amount', 'config.is_new', 'message', 'status']},
               'roles': {'admin': {'view': ['@all'], 'edit': ['@all']}, 'sales': {'view': ['message', 'status']}}},
    'layout': {'list': {'default': {'columns': [{'field': 'ida'}, {'field': 'message'}]}}},
    'behaviors': {'ida': {'type': 'readonly'}},
    'selectlists': {'category': [{'label': 'Data Anomaly', 'value': 'anomaly'}],
                    'status': [{'label': 'Active', 'value': 'active'}]},
}


# ── the people and the records ────────────────────────────────────────

def _client(email='admin@example.com', **kw):
    user = Contact.objects.create(email=email, name_first=email.split('@')[0], **({'role': 'admin'} | kw))
    client = APIClient()
    client.force_authenticate(user=user)
    return client, user


def _definition(model, edit):
    """Rewrite one model's definition, as an administrator's change to it would."""
    setting = Setting.objects.get(purpose='wc:model', parent_model=model)
    setting.config = edit(dict(setting.config or {}))
    setting.save(update_fields=['config'])
    access.clear_cache()
    definition.clear()


def _typed():
    """Records as a person typed them: each has something the rules propose to change."""
    owner = Contact.objects.create(email='owner@example.com', name_first='Owner')
    phone = Phone.objects.create(contact=owner, number='(217) 555-0100', country_code='1')
    address = Address.objects.create(contact=owner, address1='1 Main St', city='Springfield ', state='illinois',
                                     zip='627011234', country='US')
    return SimpleNamespace(owner=owner, phone=phone, address=address)


def _stored(*rows):
    return [model_to_dict(type(row).objects.get(pk=row.pk)) for row in rows]


def _proposals(**where):
    return list(AliceObservation.objects.filter(category='correction', **where).order_by('pk'))


def _proposal(record, field):
    row, = [p for p in _proposals(record_id=record.pk) if p.config['cleanup']['field'] == field
            and p.target_model == type(record).__name__.lower()]
    return row


def _decide(client, row, command):
    return client.post(f'/wcapi/alice_observation/{row.pk}/{command}/', {}, format='json')


# ── the job proposes, and writes no record ────────────────────────────

@pytest.mark.django_db
def test_one_row_per_field_change_names_record_field_was_proposed_and_method():
    typed = _typed()
    before = _stored(typed.phone, typed.address)
    result = tasks.data_cleanup_task()
    assert _stored(typed.phone, typed.address) == before, 'the job changed a record'
    assert (result['proposed'], result['read']) == (4, {'phone': 1, 'address': 1})
    said = {(p.target_model, p.record_id, p.config['cleanup']['field']):
            (p.config['cleanup']['was'], p.config['cleanup']['proposed'], p.config['cleanup']['method'], p.status)
            for p in _proposals()}
    assert said == {
        ('phone', typed.phone.pk, 'number'): ('(217) 555-0100', '+12175550100', 'repair_phone', 'proposed'),
        ('address', typed.address.pk, 'city'): ('Springfield ', 'Springfield', 'trim', 'proposed'),
        ('address', typed.address.pk, 'state'): ('illinois', 'IL', 'us_state_code', 'proposed'),
        ('address', typed.address.pk, 'zip'): ('627011234', '62701-1234', 'us_zip', 'proposed'),
    }
    number = _proposal(typed.phone, 'number')
    assert number.config['cleanup']['record'] == f'phone {typed.phone.pk}'
    assert number.config['cleanup']['masked'] == {'was': '(999) 999-9999', 'proposed': '+99999999999'}
    assert 'country_code' in number.detail, 'a confirm also sets the country code, and the row says so'
    for row in _proposals():                    # the message is read by roles that do not see the field
        assert not {'217', '627', 'Springfield', 'illinois'} & set(row.message.replace(':', ' ').split())
        assert not any(ch.isdigit() for ch in row.message.split(':')[0])
    assert not number.resolved and number.source == 'alice'


@pytest.mark.django_db
def test_each_run_writes_one_log_row_with_its_counts():
    _typed()
    tasks.data_cleanup_task()
    tasks.data_cleanup_task()
    first, second = Log.objects.filter(purpose='alice', action='data_cleanup').order_by('pk')
    assert first.config['details']['proposed'] == 4
    assert (second.config['details']['proposed'], second.config['details']['open_already']) == (0, 4)
    assert second.config['details']['decisions'] == {'repair_phone': {'proposed': 1}, 'trim': {'proposed': 1},
                                                     'us_state_code': {'proposed': 1}, 'us_zip': {'proposed': 1}}


@pytest.mark.django_db
def test_the_cap_holds_the_night_and_says_what_it_left():
    _typed()
    Setting.objects.filter(ida='alice-data-cleanup').update(config={'enabled': True, 'nightly_cap': 3})
    assert (lambda r: (r['proposed'], r['over_cap']))(tasks.data_cleanup_task()) == (3, 1)
    assert (lambda r: (r['proposed'], r['over_cap']))(tasks.data_cleanup_task()) == (1, 0)


@pytest.mark.django_db
def test_disabled_job_proposes_nothing_and_logs_it():
    _typed()
    Setting.objects.filter(ida='alice-data-cleanup').update(config={'enabled': False, 'nightly_cap': 200})
    assert tasks.data_cleanup_task() == {'skipped': 'disabled'}
    assert not _proposals()
    assert Log.objects.get(purpose='alice', action='data_cleanup').config['details'] == {'skipped': 'disabled'}


@pytest.mark.django_db
def test_missing_setting_fails_loudly():
    _typed()
    Setting.objects.filter(ida='alice-data-cleanup').delete()
    with pytest.raises(LookupError, match='alice-data-cleanup'):
        tasks.data_cleanup_task()
    assert not _proposals()
    Setting.authorized_update_or_create(ida='alice-data-cleanup', defaults={
        'purpose': 'wc:feature', 'is_active': True, 'config': {'enabled': 'yes'}})
    with pytest.raises(ValueError, match='enabled'):
        tasks.data_cleanup_task()


# ── the rules are narrow ──────────────────────────────────────────────

@pytest.mark.parametrize('number, code, expected', [
    ('(217) 555-0100', '+1', [('number', '+12175550100', 'repair_phone')]),
    ('217.555.0100 ext 12', 'US', [('number', '+12175550100 x12', 'repair_phone')]),
    ('+1 217 555 0100', '', [('number', '+12175550100', 'repair_phone')]),
    ('2175550100', '', [('number', '+12175550100', 'repair_phone_default_us')]),
    ('+12175550100', '1', [('country_code', '+1', 'country_code_plus')]),
    ('+12175550100', 'United States', [('country_code', '+1', 'country_code_plus')]),
    ('+12175550100', '+1', []),
    ('+12175550100', '', []),                   # a blank country code is not filled in on its own
    ('call Bob', '', []),
    ('555-0100', '+1', []),                     # seven digits: not a number this rule can write
    ('030 1234567', '+49', []),                 # another country is left alone
    ('030 1234567', 'Atlantis', []),            # a country the table cannot read
    ('+44 20 7946 0958', '', []),
])
def test_a_phone_is_proposed_only_as_the_door_would_store_a_code_1_number(number, code, expected):
    found = data_cleanup.phone_changes(SimpleNamespace(number=number, country_code=code))
    assert [(c['field'], c['proposed'], c['method']) for c in found] == expected


@pytest.mark.parametrize('values, expected', [
    ({'state': 'illinois', 'country': 'US'}, {'state': ('IL', 'us_state_code')}),
    ({'state': ' il ', 'country': 'US'}, {'state': ('IL', 'us_state_code')}),
    ({'state': 'IL', 'country': 'US'}, {}),
    ({'state': 'Illinois', 'country': 'CA'}, {}),               # a state is a US state only in the US
    ({'state': 'Illinois', 'country': ''}, {}),
    ({'state': 'XX', 'country': 'US'}, {}),
    ({'zip': '62701 1234', 'country': 'US'}, {'zip': ('62701-1234', 'us_zip')}),
    ({'zip': ' 62701', 'country': 'US'}, {'zip': ('62701', 'trim')}),
    ({'zip': '123456', 'country': 'US'}, {}),                   # not five and not nine: left alone
    ({'zip': '12-345', 'country': 'PL'}, {}),
    ({'zip': 'K1A 0B1', 'country': 'CA'}, {}),
    ({'zip': 'K1A 0B1 ', 'country': 'CA'}, {'zip': ('K1A 0B1', 'trim')}),
    ({'city': 'McAllen', 'address1': '5 Avenue of the Americas', 'country': 'US'}, {}),   # no case, no abbreviation
    ({'city': ' DeKalb', 'address2': 'Suite 4 ', 'country': 'GB'}, {'city': ('DeKalb', 'trim'), 'address2': ('Suite 4', 'trim')}),
])
def test_an_address_is_trimmed_and_only_a_us_state_and_zip_are_rewritten(values, expected):
    address = SimpleNamespace(**{'address1': '', 'address2': '', 'city': '', 'state': '', 'zip': '', 'country': '',
                                 'full': 'never proposed'} | values)
    found = data_cleanup.address_changes(address)
    assert {c['field']: (c['proposed'], c['method']) for c in found} == expected
    assert all(c['was'] == values[c['field']] for c in found)


@pytest.mark.django_db
def test_the_rules_agree_with_the_door():
    """What is confirmed is what the door stores, so a confirmed record is not proposed again."""
    typed = _typed()
    Phone.objects.create(number='2175550111', country_code='')
    Phone.objects.create(number='+12175550122', country_code='US')
    tasks.data_cleanup_task()
    client, _ = _client()
    for row in _proposals():
        reply = _decide(client, row, 'confirm')
        assert reply.status_code == 200, reply.content
        row.refresh_from_db()
        assert (row.status, row.config['cleanup']['applied']) == ('confirmed', row.config['cleanup']['proposed'])
    again = tasks.data_cleanup_task()
    assert (again['proposed'], again['open_already'], again['refused_before'], again['stale']) == (0, 0, 0, 0)
    typed.address.refresh_from_db()
    assert (typed.address.city, typed.address.state, typed.address.zip) == ('Springfield', 'IL', '62701-1234')
    assert sorted(Phone.objects.values_list('number', 'country_code')) == [
        ('+12175550100', '+1'), ('+12175550111', '+1'), ('+12175550122', '+1')]


# ── confirm and refuse ────────────────────────────────────────────────

@pytest.mark.django_db
def test_confirm_writes_through_the_door_and_leaves_the_clerk_alone():
    typed = _typed()
    tasks.data_cleanup_task()
    client, clerk = _client()
    clerk.refresh_from_db()
    clerk_before = (clerk.refs, clerk.version)
    version = Phone.objects.get(pk=typed.phone.pk).version
    row = _proposal(typed.phone, 'number')

    reply = _decide(client, row, 'confirm')
    assert reply.status_code == 200, reply.content
    result = reply.json()['data']['result']
    assert (result['status'], result['id']) == ('confirmed', row.pk)

    phone = Phone.objects.get(pk=typed.phone.pk)
    assert (phone.number, phone.country_code) == ('+12175550100', '+1'), "the door's own repair set the code"
    assert phone.version > version and phone.contact_id == typed.owner.pk
    row.refresh_from_db()
    assert (row.status, row.resolved, row.acknowledged_by_id) == ('confirmed', True, clerk.pk)
    assert row.config['cleanup']['applied'] == '+12175550100' and row.dt_acknowledged > 0
    assert 'alice_observation~confirm' in json.dumps(row.comments), 'who and when, in comments.process'
    clerk.refresh_from_db()
    assert (clerk.refs, clerk.version) == clerk_before, "the customer's phone was linked to the clerk (L1-001)"
    typed.owner.refresh_from_db()
    assert [e['id'] for e in typed.owner.refs['links']['phone']] == [phone.pk]
    # the other rows are untouched: each is confirmed on its own
    assert {p.status for p in _proposals(target_model='address')} == {'proposed'}
    assert _stored(typed.address)[0]['state'] == 'illinois'


@pytest.mark.django_db
def test_refuse_writes_nothing_and_the_same_change_is_not_proposed_again():
    typed = _typed()
    tasks.data_cleanup_task()
    client, clerk = _client()
    before = _stored(typed.address)
    row = _proposal(typed.address, 'state')
    reply = _decide(client, row, 'refuse')
    assert reply.status_code == 200 and reply.json()['data']['result']['status'] == 'refused'
    row.refresh_from_db()
    assert (row.status, row.resolved, row.acknowledged_by_id) == ('refused', True, clerk.pk)
    assert _stored(typed.address) == before
    for _ in range(2):
        again = tasks.data_cleanup_task()
        assert (again['proposed'], again['refused_before']) == (0, 1)
    assert len(_proposals(record_id=typed.address.pk, target_model='address')) == 3
    # the person's data changes: the refusal was of that change, not of the field for good
    Address.objects.filter(pk=typed.address.pk).update(state='indiana')
    assert tasks.data_cleanup_task()['proposed'] == 1
    assert _proposals(status='proposed', dedup_key__contains=':state:')[0].config['cleanup']['proposed'] == 'IN'


@pytest.mark.django_db
def test_a_stale_proposal_is_not_applied():
    typed = _typed()
    tasks.data_cleanup_task()
    client, _ = _client()
    row = _proposal(typed.phone, 'number')
    Phone.objects.filter(pk=typed.phone.pk).update(number='+13125550199')       # someone corrected it meanwhile
    reply = _decide(client, row, 'confirm')
    assert reply.status_code == 200, 'stale is told, not refused: a refusal would undo the mark'
    assert reply.json()['data']['result']['status'] == 'stale'
    row.refresh_from_db()
    assert (row.status, row.resolved, row.acknowledged_by_id) == ('stale', True, None)
    assert row.config['cleanup']['found'] == '+13125550199' and row.config['cleanup'].get('applied') is None
    assert Phone.objects.get(pk=typed.phone.pk).number == '+13125550199'


@pytest.mark.django_db
def test_the_sweep_marks_changed_and_deleted_targets_stale_and_a_stale_row_does_not_block():
    typed = _typed()
    tasks.data_cleanup_task()
    Phone.objects.filter(pk=typed.phone.pk).update(number='217-555-0177')
    Address.objects.filter(pk=typed.address.pk).delete()
    result = tasks.data_cleanup_task()
    assert (result['stale'], result['proposed']) == (4, 1)
    assert [p.status for p in _proposals(target_model='address')] == ['stale'] * 3
    old, new = _proposals(target_model='phone')
    assert (old.status, old.config['cleanup']['found']) == ('stale', '217-555-0177')
    assert (new.status, new.config['cleanup']['was'], new.config['cleanup']['proposed']) == (
        'proposed', '217-555-0177', '+12175550177')


@pytest.mark.django_db
def test_a_decided_row_is_final():
    typed = _typed()
    tasks.data_cleanup_task()
    client, _ = _client()
    confirmed, refused = _proposal(typed.phone, 'number'), _proposal(typed.address, 'zip')
    assert _decide(client, confirmed, 'confirm').status_code == 200
    assert _decide(client, refused, 'refuse').status_code == 200
    for row, command in ((confirmed, 'confirm'), (confirmed, 'refuse'), (refused, 'confirm'), (refused, 'refuse')):
        reply = _decide(client, row, command)
        assert (reply.status_code, reply.json()['error']['code']) == (409, 'already_decided')
    assert Address.objects.get(pk=typed.address.pk).zip == '627011234'
    other = AliceObservation.objects.create(category='anomaly', message='not a correction')
    reply = _decide(client, other, 'confirm')
    assert (reply.status_code, reply.json()['error']['code']) == (409, 'not_a_correction')


@pytest.mark.django_db
def test_an_agent_and_a_role_that_is_not_an_administrator_cannot_decide():
    typed = _typed()
    tasks.data_cleanup_task()
    row = _proposal(typed.phone, 'number')
    # sales is granted everything an administrator has on both models: the decision is still not theirs
    for model in ('alice_observation', 'phone'):
        _definition(model, lambda config: {**config, 'access': {
            **config['access'], 'roles': {**config['access']['roles'], 'sales': dict(config['access']['roles']['admin'])}}})
    for email, role in (('agent@example.com', 'agent'), ('sales@example.com', 'sales')):
        client, _ = _client(email, role=role)
        for command in ('confirm', 'refuse'):
            reply = _decide(client, row, command)
            assert (reply.status_code, reply.json()['error']['code']) == (403, 'decided_by_an_administrator'), role
    row.refresh_from_db()
    assert row.status == 'proposed' and Phone.objects.get(pk=typed.phone.pk).number == '(217) 555-0100'


@pytest.mark.django_db
def test_a_role_without_edit_on_the_field_is_refused_and_nothing_changes():
    typed = _typed()
    tasks.data_cleanup_task()
    row = _proposal(typed.phone, 'number')
    _definition('phone', lambda config: {**config, 'access': {**config['access'], 'roles': {
        **config['access']['roles'], 'admin': {**config['access']['roles']['admin'], 'edit': ['name']}}}})
    client, _ = _client()
    reply = _decide(client, row, 'confirm')
    assert (reply.status_code, reply.json()['error']['code']) == (403, 'edit_not_permitted')
    row.refresh_from_db()
    assert (row.status, row.resolved) == ('proposed', False)
    assert Phone.objects.get(pk=typed.phone.pk).number == '(217) 555-0100'


@pytest.mark.django_db
def test_a_person_cannot_make_edit_or_delete_a_proposal_or_set_a_decision_by_a_save():
    typed = _typed()
    tasks.data_cleanup_task()
    client, _ = _client(is_superuser=True, is_staff=True)
    row = _proposal(typed.phone, 'number')
    for body in ({'status': 'confirmed'}, {'status': 'active'}, {'message': 'mine'}, {'record_id': 1},
                 {'category': 'anomaly'}, {'config': {'cleanup': {'proposed': '+19995550100'}}}):
        reply = client.put(f'/wcapi/alice_observation/{row.pk}/', body, format='json')
        assert (reply.status_code, reply.json()['error']['code']) == (409, 'correction_is_decided_by_command'), body
    reply = client.delete(f'/wcapi/alice_observation/{row.pk}/')
    assert (reply.status_code, reply.json()['error']['code']) == (409, 'correction_is_kept')
    unchanged = AliceObservation.objects.get(pk=row.pk)
    assert (unchanged.status, unchanged.message, unchanged.config) == (row.status, row.message, row.config)

    other = AliceObservation.objects.create(category='anomaly', message='an anomaly', status='active')
    reply = client.put(f'/wcapi/alice_observation/{other.pk}/', {'category': 'correction'}, format='json')
    assert (reply.status_code, reply.json()['error']['code']) == (409, 'correction_is_decided_by_command')
    for status in data_cleanup.STATUSES:
        reply = client.put(f'/wcapi/alice_observation/{other.pk}/', {'status': status}, format='json')
        assert (reply.status_code, reply.json()['error']['code']) == (400, 'status_is_a_decision'), status
    assert client.put(f'/wcapi/alice_observation/{other.pk}/', {'resolved': True}, format='json').status_code == 200
    other.refresh_from_db()
    assert (other.category, other.status, other.resolved) == ('anomaly', 'active', True)
    assert Phone.objects.get(pk=typed.phone.pk).number == '(217) 555-0100'


# ── the list, and who sees the values ─────────────────────────────────

@pytest.mark.django_db
def test_the_console_lists_one_line_per_change_and_the_log_of_anomalies_lists_none():
    typed = _typed()
    tasks.data_cleanup_task()
    AliceObservation.objects.create(category='anomaly', message='an anomaly', target_model='phone')
    client, _ = _client()
    assert _decide(client, _proposal(typed.address, 'city'), 'refuse').status_code == 200
    rows = client.get('/wcapi/alice_observation/', {'category__in': 'correction', 'status__in': 'proposed'}
                      ).json()['data']['results']
    assert sorted((r['target_model'], r['record_id'], r['config']['cleanup']['field'],
                   r['config']['cleanup']['was'], r['config']['cleanup']['proposed']) for r in rows) == [
        ('address', typed.address.pk, 'state', 'illinois', 'IL'),
        ('address', typed.address.pk, 'zip', '627011234', '62701-1234'),
        ('phone', typed.phone.pk, 'number', '(217) 555-0100', '+12175550100')]
    found = client.get('/wcapi/alice_observation/', change.SEARCH['config']['filters']).json()['data']['results']
    assert sorted(r['id'] for r in found) == sorted(r['id'] for r in rows), 'the stored search is the same list'
    log = client.get('/wcapi/alice_observation/', unusual.SEARCH['config']['filters']).json()['data']['results']
    assert [r['message'] for r in log] == ['an anomaly']
    # the Help dialog's notes on a phone leave the proposals out
    notes = client.get('/wcapi/alice_observation/', {'target_model': 'phone', 'resolved': 'false',
                                                     'exclude__category': 'correction'}).json()['data']['results']
    assert [r['message'] for r in notes] == ['an anomaly']


@pytest.mark.django_db
def test_a_role_granted_the_list_is_not_given_the_customers_values():
    typed = _typed()
    tasks.data_cleanup_task()
    _definition('alice_observation', lambda config: {**change.with_console(config), 'access': {
        **change.with_console(config)['access'], 'roles': {**config['access']['roles'], 'sales': {
            'view': ['id', 'message', 'category', 'status', 'target_model', 'record_id'], 'edit': [], 'scope': {}}}}})
    client, _ = _client('sales@example.com', role='sales')
    reply = client.get('/wcapi/alice_observation/', {'category__in': 'correction'})
    assert reply.status_code == 200, reply.content
    rows = reply.json()['data']['results']
    assert len(rows) == 4
    text = json.dumps(rows)
    assert 'cleanup' not in text
    for value in ('555', '0100', 'Springfield', 'illinois', '62701'):
        assert value not in text, value


@pytest.mark.django_db
def test_what_is_exported_for_wc_hq_is_masked(tmp_path):
    typed = _typed()
    tasks.data_cleanup_task()
    client, _ = _client()
    assert _decide(client, _proposal(typed.phone, 'number'), 'confirm').status_code == 200
    AliceObservation.objects.create(category='anomaly', message='moved', config={'amount': 40.0})
    out = tmp_path / 'learning.json'
    call_command('alice_export_learning', days=1, output=str(out))
    text = out.read_text()
    for value in ('555', '0100', 'Springfield', 'illinois', '62701'):
        assert value not in text, value
    sent = {o['id']: o for o in json.loads(text)['observations']}
    row = sent[_proposal(typed.phone, 'number').pk]
    assert row['status'] == 'confirmed'
    assert row['config'] == {'cleanup': {'field': 'number', 'method': 'repair_phone',
                                         'masked': {'was': '(999) 999-9999', 'proposed': '+99999999999'}}}
    assert {'amount': 40.0} in [o['config'] for o in sent.values()], 'any other observation leaves as it was'


def test_a_mask_keeps_the_shape_and_none_of_the_value():
    assert data_cleanup.mask('+1 (217) 555-0100 x12') == '+9 (999) 999-9999 A99'
    assert data_cleanup.mask(' Zürich 8001') == ' AAAAAA 9999'
    assert data_cleanup.mask(None) == ''


# ── the definition, wherever it ships ─────────────────────────────────

def test_an_installed_definition_gains_the_console_once():
    new = change.with_console(OLD)
    assert [o['value'] for o in new['selectlists']['category']] == ['anomaly', 'correction']
    assert [o['value'] for o in new['selectlists']['status']] == ['active', *data_cleanup.STATUSES]
    assert [c['field'] for c in new['layout']['list']['cleanup']['columns']] == [
        'config.cleanup.record', 'target_model', 'config.cleanup.field', 'config.cleanup.was',
        'config.cleanup.proposed', 'config.cleanup.method', 'status', 'dt_created']
    assert all(c['label'] == c['field'].split('.')[-1] for c in new['layout']['list']['cleanup']['columns'])
    assert new['layout']['list']['default'] == OLD['layout']['list']['default'], 'the default list is not touched'
    assert new['behaviors']['config.cleanup.record'] == {
        'type': 'record_link', 'label': 'record', 'model_field': 'target_model', 'id_field': 'record_id'}
    assert set(change.LEAVES) <= set(new['access']['sets']['all'])
    assert new['access']['roles'] == OLD['access']['roles'], 'no named role is given a customer value'
    assert 'status' not in new['behaviors'], 'no screen offers a decision as an edit'
    assert change.with_console(new) == new, 'a second run changes nothing'
    assert not access.validate_access('alice_observation', {'sets': {'all': change.LEAVES},
                                                            'roles': {'admin': {'view': ['@all'], 'edit': []}}})


def test_the_bundles_the_layouts_and_the_seed_ship_the_same_console():
    for name in ('backend/init-bundle.json', 'backend/demo-bundle.json', 'backend/settings-bundle.json',
                 'settings-bundle.json'):
        data = json.loads((BACKEND.parent / name).read_text())
        config, = [s['config'] for s in data['settings']
                   if s['purpose'] == 'wc:model' and s['parent_model'] == 'alice_observation']
        assert change.with_console(config) == config, name
        assert config['layout']['list']['cleanup'] == change.LIST, name
        # the older root bundle lists no categories, so none is refused there; where there is a list, it is on it
        categories = config['selectlists'].get('category')
        assert categories is None and name == 'settings-bundle.json' or 'correction' in {o['value'] for o in categories}, name
        assert set(data_cleanup.STATUSES) <= {o['value'] for o in config['selectlists']['status']}, name
        assert not set(data_cleanup.STATUSES) & {o['value'] for o in config['behaviors']['status']['options']}, name
        for role, block in config['access']['roles'].items():
            assert not [leaf for leaf in block.get('view', []) if leaf.startswith('config.cleanup')], (name, role)
        reports = data.get('reports') or (data.get('data') or {}).get('core.Report')
        if reports:
            search, = [r for r in reports if r['uuid'] == change.SEARCH['uuid']]
            assert {k: search[k] for k in change.SEARCH} == change.SEARCH, name
    designed = json.loads(Path(layouts.DESIGNED).read_text())['alice_observation']
    assert change.with_console_layout(designed) == designed
    assert designed['list']['cleanup'] == change.LIST
    seeded, = [p for p in SEARCH_PRESETS if p['ida'] == change.SEARCH['ida']]
    assert seeded == {k: change.SEARCH[k] for k in seeded}


@pytest.mark.django_db
def test_the_migration_makes_the_search_and_the_switch_once_and_the_job_writes_listed_values():
    from django.apps import apps
    setting = Setting.objects.get(purpose='wc:model', parent_model='alice_observation')
    Setting.objects.filter(pk=setting.pk).update(config={**setting.config, 'layout': OLD['layout'],
                                                         'selectlists': OLD['selectlists']})
    Report.objects.filter(target_model='alice_observation').delete()
    Setting.objects.filter(ida='alice-data-cleanup').delete()
    for _ in range(2):
        change.forward(apps, None)
    assert Report.objects.filter(target_model='alice_observation', name='Proposed corrections',
                                 purpose='search-stored').count() == 1
    switch = Setting.objects.get(purpose='wc:feature', ida='alice-data-cleanup')
    assert (switch.config, switch.is_active) == ({'enabled': True, 'nightly_cap': 200}, True)
    setting.refresh_from_db()
    assert not access.validate_access('alice_observation', setting.config['access'])
    definition.clear()
    # With the lists in force, the job's category and status are listed values: a system writer of an
    # unlisted one is refused (save._values_are_listed).
    _typed()
    result = tasks.data_cleanup_task()
    assert (result['proposed'], result['errors']) == (4, 0)


@pytest.mark.django_db
def test_without_the_listed_values_the_job_reports_its_errors():
    """The old definition's lists refuse `correction`: the run says so in its result and its Log row."""
    _definition('alice_observation', lambda config: {**config, 'selectlists': OLD['selectlists']})
    _typed()
    result = tasks.data_cleanup_task()
    assert (result['proposed'], result['errors']) == (0, 4)
    assert 'correction' in result['first_error']
    assert Log.objects.get(purpose='alice', action='data_cleanup').config['details']['errors'] == 4
