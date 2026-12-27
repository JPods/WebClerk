"""Checklists asked in rounds, answered by id, signed off and tallied (Bill, 2026-12-26, Q695, Q697)."""
import json
import uuid
from pathlib import Path

import pytest
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.core.models import Action, Contact
from apps.core.services.door import Actor
from apps.core.services.save import save_record
from apps.docs.models import Document, QuestionAnswer
from apps.docs.services import checklists

pytestmark = pytest.mark.django_db


def _person(role='admin', **fields):
    return Contact.objects.create(email=f'{role}-{uuid.uuid4().hex[:8]}@example.com', role=role, **fields)


def _post(user, path, **body):
    client = APIClient()
    client.force_authenticate(user=user)
    return client.post(f'/wcapi/{path}/', body, format='json')


def _ok(response):
    assert response.status_code == 200, response.content
    return response.json()['data']['result']


def _refused(response, status, code):
    assert response.status_code == status and code in str(response.content), response.content


def _patch(user, entry, **body):
    client = APIClient()
    client.force_authenticate(user=user)
    entry.refresh_from_db()
    return client.patch(f'/wcapi/question_answer/{entry.pk}/', {'version': entry.version, **body}, format='json')


def _save_set(questions, pk=None, name='Installation', purpose=checklists.TEMPLATE, branch='questions'):
    data = {'name': name, 'status': 'active', 'purpose': purpose, 'config': {branch: questions}}
    if pk:
        data.update(id=pk, version=Document.objects.get(pk=pk).version)
    return save_record(Actor.system(source='test'), data, model_key='document').obj


@pytest.fixture
def bill():
    return _person(attention='Bill')


@pytest.fixture
def the_set():
    return _save_set([{'question': 'Is the column plumb?', 'answers': ['Yes', 'No', 'Damaged']},
                      {'question': 'Is the panel sound?', 'answers': ['Yes', 'Damaged']}])


@pytest.fixture
def job():
    return Action.objects.create(action={'en': 'Install column 4'}, status='open')


def _ask(user, job, the_set, **more):
    return _ok(_post(user, f'action/{job.pk}/ask_set', document_id=the_set.pk, **more))


def _round(job, number=1):
    return list(QuestionAnswer.objects.filter(parent_model='action', parent_id=job.pk, purpose='checklist',
                                              round=number).order_by('sequence'))


def _id(words):
    return next(a['id'] for a in checklists.standard_answers().values() if a['answer'] == words)


def _answer(user, entry, **body):
    return _post(user, f'question_answer/{entry.pk}/answer', **body)


def _sign(user, job, the_set=None, **body):
    return _post(user, f'action/{job.pk}/sign_off', **({'document_id': the_set.pk} if the_set else {}), **body)


# ── ids ──

def test_a_saved_set_has_ids_and_one_answer_is_one_id_everywhere(the_set):
    first, second = the_set.config['questions']
    assert first['id'] != second['id'] and first['uuid'] and first['rev'] == 1
    assert set(first['answer_ids']) & set(second['answer_ids']) == {_id('Yes'), _id('Damaged')}
    assert len(checklists.standard_answers()) == 3


def test_words_change_keeps_the_id_and_a_dropped_question_stays_inactive(the_set):
    first, second = the_set.config['questions']
    again = _save_set([{**first, 'question': 'Is the column vertical?'}], pk=the_set.pk)
    kept = {q['id']: q for q in again.config['questions']}
    assert kept[first['id']]['rev'] == 2 and kept[first['id']]['uuid'] == first['uuid']
    assert kept[second['id']]['is_active'] is False


def test_a_copied_set_keeps_question_ids_and_a_foreign_id_is_given_anew(the_set):
    first = the_set.config['questions'][0]
    copy = _save_set([dict(first)], name='Copy')
    assert copy.config['questions'][0]['id'] == first['id']
    foreign = _save_set([{'id': first['id'], 'uuid': str(uuid.uuid4()), 'question': 'From elsewhere?',
                          'answers': ['Yes']}], name='Foreign')
    assert foreign.config['questions'][0]['id'] != first['id']
    assert foreign.config['questions'][0]['answer_ids'] == [_id('Yes')]


def test_an_answer_id_that_is_not_listed_and_a_second_list_are_refused(the_set):
    from apps.core.services.door import Refused
    with pytest.raises(Refused) as e:
        _save_set([{'question': 'Q?', 'answer_ids': [999999]}], name='Bad')
    assert e.value.code == 'answer_not_listed'
    with pytest.raises(Refused) as e:
        _save_set([{'answer': 'Maybe'}], name='Second', purpose=checklists.ANSWERS, branch='answers')
    assert e.value.code == 'one_list_of_answers'


def test_the_shipped_sets_seed_twice_and_keep_their_ids(demo_data):         # --force is for demo data (Q569)
    call_command('seed_qa_templates')
    ids = {d.pk: [q['id'] for q in d.config['questions']] for d in checklists._documents(checklists.TEMPLATE)}
    call_command('seed_qa_templates', force=True)
    assert ids == {d.pk: [q['id'] for q in d.config['questions']] for d in checklists._documents(checklists.TEMPLATE)}
    assert len(ids) == 7 and all(isinstance(i, int) for row in ids.values() for i in row)


# ── rounds and answers ──

def test_asking_twice_before_an_answer_makes_one_round_and_after_it_two(bill, job, the_set):
    assert _ask(bill, job, the_set)['made'] is True
    assert _ask(bill, job, the_set) == {'round': 1, 'asked': 2, 'made': False}
    _ok(_answer(bill, _round(job)[0], answer_ids=[_id('Yes')]))
    assert _ask(bill, job, the_set)['round'] == 2


def test_what_was_asked_stays_when_the_set_changes_or_goes(bill, job, the_set):
    _ask(bill, job, the_set)
    pk, first = the_set.pk, the_set.config['questions'][0]
    _save_set([{**first, 'question': 'Changed?'}], pk=pk)
    Document.objects.filter(pk=pk).delete()
    entry = _round(job)[0]
    assert entry.question == 'Is the column plumb?' and entry.document_id == pk
    _ok(_answer(bill, entry, answer_ids=[_id('Yes')]))


def test_an_answer_keeps_its_ids_words_and_who(bill, job, the_set):
    _ask(bill, job, the_set)
    entry = _round(job)[0]
    _ok(_answer(bill, entry, answer_ids=[_id('No'), _id('Damaged')], text='bolt sheared'))
    entry.refresh_from_db()
    assert entry.answer_ids == [_id('No'), _id('Damaged')] and entry.answer == 'No; Damaged; bolt sheared'
    assert entry.answered_by['id'] == bill.pk and entry.dt_completed and entry.status == 'complete'
    _ok(_answer(bill, entry, text=' yes '))                # a standard answer typed is that answer
    entry.refresh_from_db()
    assert entry.answer_ids == [_id('Yes')] and entry.config['checklist']['typed'] == ''
    second = _round(job)[1]
    _refused(_answer(bill, second, answer_ids=[_id('No')]), 400, 'answer_not_offered')
    _refused(_answer(bill, second), 400, 'text_required')


def test_a_save_does_not_answer_or_move_an_asked_entry(bill, job, the_set):
    _ask(bill, job, the_set)
    entry = _round(job)[0]
    _refused(_patch(bill, entry, answer='Yes'), 400, 'answer_by_command')
    _refused(_patch(bill, entry, parent_id=1), 400, 'answer_by_command')
    before = (entry.question_id, entry.round, entry.document_id)
    _patch(bill, entry, question_id=1, round=9, answer_ids=[1], document_id=5)
    entry.refresh_from_db()
    assert (entry.question_id, entry.round, entry.document_id) == before and entry.answer_ids == []


# ── signoff ──

def test_signing_for_someone_keeps_both_names_the_call_and_the_open_items(bill, job, the_set):
    _ask(bill, job, the_set)
    _ok(_answer(bill, _round(job)[0], answer_ids=[_id('Yes')]))
    done = _ok(_sign(bill, job, the_set, for_name='Jane Doe', note='approved by phone'))
    assert (done['answered'], done['open'], done['action_complete']) == (1, 1, True)
    row = QuestionAnswer.objects.get(pk=done['signoff_id'])
    signed = row.config['signoff']
    assert row.answered_by['id'] == bill.pk and signed['for_name'] == 'Jane Doe'
    assert [e['answer'] for e in signed['entries']] == ['Yes', '']
    assert signed['sha256'] == checklists.fingerprint(checklists.as_signed(_round(job)))
    job.refresh_from_db()
    for record in (row, job):
        assert any('Jane Doe' in c['mgs'] and 'approved by phone' in c['mgs'] for c in record.comments['process'])
    assert job.status == 'complete' and job.kanban_column == 'Complete' and job.dt_completed


def test_a_signed_round_is_not_changed_deleted_or_signed_again(bill, job, the_set):
    _ask(bill, job, the_set)
    entry = _round(job)[0]
    done = _ok(_sign(bill, job, the_set))
    row = QuestionAnswer.objects.get(pk=done['signoff_id'])
    _refused(_answer(bill, entry, answer_ids=[_id('Yes')]), 409, 'signed_off')
    _refused(_sign(bill, job, the_set), 409, 'signed_off')
    client = APIClient()
    client.force_authenticate(user=bill)
    for record in (entry, row):
        _refused(_patch(bill, record, status='open'), 409, 'signed_off')
        _refused(client.delete(f'/wcapi/question_answer/{record.pk}/'), 409, 'signed_off')
    assert QuestionAnswer.objects.filter(pk__in=[entry.pk, row.pk]).count() == 2


def test_a_signoff_is_not_made_by_a_save(bill, job):
    entry = QuestionAnswer.objects.create(purpose='checklist', question='?', status='open')
    _refused(_patch(bill, entry, purpose='signoff'), 400, 'signoff_by_command')


def test_a_correction_starts_from_what_was_signed(bill, job, the_set):
    _ask(bill, job, the_set)
    _refused(_post(bill, f'action/{job.pk}/ask_set', document_id=the_set.pk, corrects=1), 409, 'round_not_signed')
    _ok(_answer(bill, _round(job)[0], answer_ids=[_id('Yes')]))
    _ok(_sign(bill, job, the_set))
    assert _ask(bill, job, the_set, corrects=1)['round'] == 2
    first, second = _round(job, 2)
    assert first.answer_ids == [_id('Yes')] and second.answer_ids == []
    _refused(_post(bill, f'action/{job.pk}/ask_set', document_id=the_set.pk, corrects=1), 409, 'already_corrected')


def test_an_action_is_complete_when_its_last_set_is_signed_and_signs_with_none(bill, job, the_set):
    other = _save_set([{'question': 'Site clean?', 'answers': ['Yes']}], name='Close out')
    _ask(bill, job, the_set)
    _ask(bill, job, other)
    assert _ok(_sign(bill, job, the_set))['action_complete'] is False
    job.refresh_from_db()
    assert job.status == 'open'
    assert _ok(_sign(bill, job, other))['action_complete'] is True
    plain = Action.objects.create(action={'en': 'Call the city'}, status='open')
    assert _ok(_sign(bill, plain))['action_complete'] is True
    assert _ok(_sign(bill, plain))['round'] == 2           # reopened work may be signed again


def test_a_portal_login_neither_asks_nor_signs_nor_tallies(job, the_set):
    customer = _person('customer')
    for path in (f'action/{job.pk}/ask_set', f'action/{job.pk}/sign_off', 'question_answer/tally'):
        assert _post(customer, path, document_id=the_set.pk).status_code in (403, 404), path


@pytest.fixture
def shipped_roles():
    """The access a new installation has (init-bundle.json)."""
    from apps.core.models import Setting
    from apps.core.services import access
    bundle = json.loads((Path(__file__).resolve().parents[1] / 'init-bundle.json').read_text())
    for row in bundle['settings']:
        if row['purpose'] == 'wc:model' and row['parent_model'] in ('action', 'document', 'question_answer'):
            Setting.objects.filter(purpose='wc:model', parent_model=row['parent_model']).update(config=row['config'])
    access.clear_cache()
    yield
    access.clear_cache()


def test_the_installer_who_is_no_admin_asks_reads_answers_and_signs(shipped_roles, the_set):
    crew = _person('production')
    job = Action.objects.create(action={'en': 'Install column 6'}, status='open', security_level=1)
    _ask(crew, job, the_set)
    client = APIClient()
    client.force_authenticate(user=crew)
    rows = client.get('/wcapi/question_answer/', {'parent_model': 'action', 'parent_id': job.pk}).json()['data']['results']
    assert [r['question'] for r in rows] == ['Is the column plumb?', 'Is the panel sound?']
    assert rows[0]['config']['checklist']['answers']
    _ok(_answer(crew, _round(job)[0], answer_ids=[_id('Yes')]))
    done = _ok(_sign(crew, job, the_set))
    assert done['action_complete'] is True
    assert client.get(f"/wcapi/question_answer/{done['signoff_id']}/").status_code == 200


def test_a_signoff_is_as_hidden_as_the_entries_it_copies(bill, job, the_set):
    _ask(bill, job, the_set)
    QuestionAnswer.objects.filter(pk=_round(job)[0].pk).update(security_level=0)
    done = _ok(_sign(bill, job, the_set))
    assert QuestionAnswer.objects.get(pk=done['signoff_id']).security_level == 0


@pytest.mark.parametrize('role', ['customer', 'vendor', 'rep'])
def test_outside_roles_ask_answer_sign_and_tally_nothing(shipped_roles, bill, the_set, role):
    job = Action.objects.create(action={'en': 'Install column 7'}, status='open', security_level=1)
    _ask(bill, job, the_set)
    entry, who = _round(job)[0], _person(role)
    for path in (f'action/{job.pk}/ask_set', f'action/{job.pk}/sign_off', f'question_answer/{entry.pk}/answer',
                 f'document/{the_set.pk}/tally'):
        assert _post(who, path, document_id=the_set.pk, text='Yes').status_code in (403, 404), path
    assert _patch(who, entry, status='complete').status_code in (403, 404)
    client = APIClient()
    client.force_authenticate(user=who)
    assert 'column plumb' not in str(client.get('/wcapi/question_answer/', {'parent_id': job.pk}).content)
    assert QuestionAnswer.objects.filter(parent_id=job.pk, parent_model='action').count() == 2
    entry.refresh_from_db()
    assert not entry.answer and entry.status == 'open'


def test_a_tally_shows_a_role_only_what_it_reads(shipped_roles, bill, job, the_set):
    from apps.core.models import Setting
    from apps.core.services import access
    setting = Setting.objects.get(purpose='wc:model', parent_model='question_answer')
    setting.config['access']['roles']['production']['view'] = ['id', 'question', 'answer', 'answer_ids', 'round']
    Setting.objects.filter(pk=setting.pk).update(config=setting.config)
    access.clear_cache()
    crew = _person('production')
    _ask(bill, job, the_set)
    assert _ok(_post(crew, f'document/{the_set.pk}/tally', by='round'))['questions']
    _refused(_post(crew, f'document/{the_set.pk}/tally', by='person'), 403, 'command_not_permitted')


def test_a_locked_document_takes_a_checklist_and_its_signoff_and_nothing_else_of_it_changes(bill, the_set):
    from apps.transactions.models import Order
    order = Order.objects.create(status='open', security_level=1)
    locked = _post(bill, f'order/{order.pk}/lock', reason='Invoiced')
    assert locked.status_code == 200, locked.content
    before = Order.objects.filter(pk=order.pk).values().get()
    _ok(_post(bill, f'order/{order.pk}/ask_set', document_id=the_set.pk))
    _ok(_post(bill, f'order/{order.pk}/sign_off', document_id=the_set.pk))
    after = Order.objects.filter(pk=order.pk).values().get()
    assert {k for k in after if after[k] != before[k]} == {'comments'} and after['status'] == 'locked'
    _refused(_post(bill, f'order/{order.pk}/close'), 409, 'document_locked')


# ── the tally ──

def test_the_tally_counts_over_records_and_gives_a_corrected_round_way(bill, job, the_set):
    other = Action.objects.create(action={'en': 'Install column 5'}, status='open')
    plumb = the_set.config['questions'][0]['id']
    for where, words in ((job, 'Damaged'), (other, 'Yes')):
        _ask(bill, where, the_set)
        _ok(_answer(bill, _round(where)[0], answer_ids=[_id(words)]))
    _ok(_sign(bill, job, the_set))
    _ask(bill, job, the_set, corrects=1)
    _ok(_answer(bill, _round(job, 2)[0], answer_ids=[_id('Yes')], text='shimmed'))

    def counts(**body):
        rows = _ok(_post(bill, f'document/{the_set.pk}/tally', question_id=plumb, **body))['questions']
        return [(r['asked'], r['signed'], {a['answer']: a['count'] for a in r['answers']}, r['typed']) for r in rows]

    typed = [{'answer': 'shimmed', 'count': 1}]
    assert counts() == [(2, 0, {'Yes': 2}, typed)]
    assert counts(rounds='all') == [(3, 1, {'Yes': 2, 'Damaged': 1}, typed)]
    assert len(counts(by='parent')) == 2 and len(counts(by='month')) == 1
    _ask(bill, other, the_set)                                 # a repeat counts beside the first
    assert counts()[0][0] == 3
    the_set.refresh_from_db()
    assert not (the_set.comments or {}).get('process')         # counting leaves no mark on the set


# ── what the panel reads (frontend ChecklistPanel.tsx) ──

def test_the_lists_give_the_panel_its_sets_and_its_rounds(bill, job, the_set):
    _ask(bill, job, the_set)
    client = APIClient()
    client.force_authenticate(user=bill)
    sets = client.get('/wcapi/document/', {'purpose': 'checklist', 'is_active': 'true'})
    assert [r['id'] for r in sets.json()['data']['results']] == [the_set.pk], sets.content
    rows = client.get('/wcapi/question_answer/', {'parent_model': 'action', 'parent_id': job.pk}).json()['data']['results']
    assert len(rows) == 2 and rows[0]['round'] == 1 and rows[0]['answer_ids'] == []
    assert rows[0]['config']['checklist']['set'] == 'Installation'
    assert {a['answer'] for a in rows[0]['config']['checklist']['answers']} == {'Yes', 'No', 'Damaged'}


# ── in a data package ──

def test_a_package_with_a_signed_round_names_only_records_it_holds(bill, job, the_set):
    from apps.core.services.bundle_references import outside
    _ask(bill, job, the_set)
    _ok(_answer(bill, _round(job)[0], answer_ids=[_id('Yes')]))
    _ok(_sign(bill, job, the_set, for_id=bill.pk))
    _ask(bill, job, the_set, corrects=1)
    data = {model._meta.label: [{f.attname: getattr(row, f.attname) for f in model._meta.concrete_fields}
                                for row in model.objects.all()] for model in (Contact, Document, QuestionAnswer, Action)}
    # Of the checklist's own rows: what else a contact or an action names is not asked here.
    found = [(ref.path, ref.value, ref.fault) for label, _row, ref in outside(data) if label.startswith('docs.')]
    assert found == []


# ── the printed signoff ──

# ── who may sign: the company's switch for agent logins ──

def _company():
    from apps.core.models import Setting
    return Setting.objects.get(purpose='wc:company_profile')


def _switch(user, on):
    return _post(user, f'setting/{_company().pk}/agent_sign_off', on=on)


@pytest.fixture
def alice():
    return _person('agent', attention='Alice')


@pytest.fixture
def crew_job():
    """A job the company's people and its agents see; `job` is level 0, an admin's."""
    return Action.objects.create(action={'en': 'Install column 7'}, status='open', security_level=1)


def test_as_shipped_an_agent_asks_answers_and_comments_and_a_person_signs(shipped_roles, bill, alice, crew_job, the_set):
    assert checklists.agents_may_sign_off() is False
    _ask(alice, crew_job, the_set)
    _ok(_answer(alice, _round(crew_job)[0], answer_ids=[_id('Yes')]))
    _ok(_post(alice, f'action/{crew_job.pk}/comment', text='Bill has the photos'))
    for body in ({'the_set': the_set}, {}, {'the_set': the_set, 'for_name': 'Bill'}):
        refused = _sign(alice, crew_job, **body)
        _refused(refused, 403, 'person_signs')
        assert 'person signs' in str(refused.content)
    assert not QuestionAnswer.objects.filter(purpose='signoff').exists()
    assert Action.objects.get(pk=crew_job.pk).status == 'open'
    _ok(_sign(bill, crew_job, the_set))


def test_switched_on_an_agent_signs_and_the_signoff_says_an_agent_did(shipped_roles, bill, alice, crew_job, the_set):
    assert _ok(_switch(bill, True)) == {'agents': True}
    _ask(alice, crew_job, the_set)
    _ok(_sign(alice, crew_job, the_set, for_name='Bill'))
    row = QuestionAnswer.objects.get(purpose='signoff')
    assert row.config['signoff']['by_agent'] is True and row.config['signoff']['by'] == 'Alice'
    assert row.answered_by['id'] == alice.pk and row.answered_by['email'] == alice.email
    crew_job.refresh_from_db()
    for told in (row.answer, json.dumps(row.comments), json.dumps(crew_job.comments)):
        assert f'by an agent login, Alice ({alice.email})' in told
    client = APIClient()
    client.force_authenticate(user=bill)
    assert '"by_agent":true' in client.get(f'/wcapi/question_answer/{row.pk}/').content.decode().replace(' ', '')
    _ok(_switch(bill, False))
    _refused(_sign(alice, crew_job), 403, 'person_signs')


@pytest.mark.parametrize('on', [False, True])
def test_a_person_signs_whichever_way_the_switch_is(shipped_roles, bill, crew_job, the_set, on):
    _ok(_switch(bill, on))
    person = _person('production', attention='Pat')
    _ask(person, crew_job, the_set)
    _ok(_sign(person, crew_job, the_set))
    row = QuestionAnswer.objects.get(purpose='signoff')
    assert row.config['signoff']['by_agent'] is False and 'agent' not in row.answer


def test_an_agent_is_known_by_its_contact_or_its_address_whatever_flag_it_carries(settings, job):
    settings.ALICE_WC_EMAIL = 'alice@farm.example'
    for agent in (_person('agent', is_superuser=True),
                  Contact.objects.create(email='alice@farm.example', role='admin')):
        _refused(_sign(agent, job), 403, 'person_signs')
        assert _switch(agent, True).status_code == 403 and not checklists.agents_may_sign_off()


@pytest.mark.parametrize('role', ['agent', 'sales', 'production', 'accounting', 'support', 'rep', 'customer'])
def test_only_the_owner_and_an_admin_change_the_switch(role):
    user, company = _person(role), _company()
    assert _switch(user, True).status_code in (403, 404)
    client = APIClient()
    client.force_authenticate(user=user)
    for send in (client.put, client.patch):
        assert send(f'/wcapi/setting/{company.pk}/', {'version': company.version, 'config': {
            **company.config, 'sign_off': {'agents': True}}}, format='json').status_code in (403, 404)
    assert checklists.agents_may_sign_off() is False
    for may in (_person('admin'), _person('sales', is_superuser=True)):
        _ok(_switch(may, True))
        assert checklists.agents_may_sign_off() is True
        _ok(_switch(may, False))
    assert may.email in json.dumps(_company().comments)


def test_the_switch_is_true_or_false_and_is_the_company_profiles(bill, the_set):
    from django.core.exceptions import ValidationError
    from apps.core.models import Setting
    for wrong in ('true', 1, None):
        _refused(_switch(bill, wrong), 400, 'on_required')
    other = Setting.objects.exclude(purpose='wc:company_profile').first()
    if other:
        _refused(_post(bill, f'setting/{other.pk}/agent_sign_off', on=True), 400, 'not_the_company_profile')
    for wrong in ({'agents': 'yes'}, 'on'):
        company = _company()
        company.config = {**company.config, 'sign_off': wrong}
        with pytest.raises(ValidationError):
            company.save()


def test_a_file_does_not_let_agents_sign():
    from apps.core.services.bundle_authority import AuthorityRefused, refuse_authority
    row = {'uuid': str(_company().uuid), 'purpose': 'wc:company_profile', 'ida': 'company-profile'}
    refuse_authority(settings=[{**row, 'config': {'sign_off': {'agents': False}}}])
    with pytest.raises(AuthorityRefused) as refused:
        refuse_authority(settings=[{**row, 'config': {'sign_off': {'agents': True}}}])
    assert 'config.sign_off' in refused.value.wrong[0]
    with pytest.raises(AuthorityRefused):                        # a row that does not say what it is
        refuse_authority(settings=[{'ida': 'company-profile', 'config': {'sign_off': {'agents': True}}}])


def _set_switch(on):
    """The stored value itself, as an earlier day left it."""
    from apps.core.models import Setting
    company = _company()
    config = {k: v for k, v in company.config.items() if k != 'sign_off'}
    Setting.objects.filter(pk=company.pk).update(config=config if on is None else {**config, 'sign_off': {'agents': on}})


@pytest.mark.parametrize('stored', [None, False, True])
@pytest.mark.parametrize('role', ['sales', 'agent'])
def test_no_save_changes_the_switch_not_even_a_superusers(role, stored):
    _set_switch(stored)
    other = stored is not True
    client = APIClient()
    client.force_authenticate(user=_person(role, is_superuser=True))
    config = _company().config
    for body in ({'config': {**config, 'sign_off': {'agents': other}}}, {'config': {'sign_off': {'agents': other}}},
                 {'config': {'mode': 'update', 'value': {'sign_off': {'agents': other}}}},
                 {'config.sign_off': {'agents': other}}, {'config.sign_off.agents': other}):
        company = _company()
        answer = client.put(f'/wcapi/setting/{company.pk}/', {'version': company.version, **body}, format='json')
        if answer.status_code == 200:                    # a dotted key the field filter leaves out, and says so
            assert 'config' not in body and 'Not saved: config.sign_off' in str(answer.content), body
        else:
            _refused(answer, 403, 'sign_off_by_command')
        assert _company().config.get('sign_off') == config.get('sign_off'), body


@pytest.mark.parametrize('stored', [None, True])
def test_a_save_of_the_whole_profile_keeps_the_switch_as_it_is(stored):
    _set_switch(stored)
    client = APIClient()
    client.force_authenticate(user=_person('sales', is_superuser=True))
    had = _company().config.get('sign_off')
    for sign_off in ({}, {'sign_off': had} if had else {'sign_off': {}}):
        company = _company()
        config = {k: v for k, v in company.config.items() if k != 'sign_off'}
        tagline = f'Said {len(sign_off)}'
        answer = client.put(f'/wcapi/setting/{company.pk}/', {'version': company.version, 'config': {
            **config, 'company': {**(config.get('company') or {}), 'tagline': tagline}, **sign_off}}, format='json')
        assert answer.status_code == 200, answer.content
        assert _company().config['company']['tagline'] == tagline and _company().config.get('sign_off') == had
    for gone in ('config.sign_off', 'config.sign_off.agents', 'config'):
        company = _company()
        client.put(f'/wcapi/setting/{company.pk}/', {'version': company.version, gone: {'mode': 'delete'}}, format='json')
        assert _company().config.get('sign_off') == had, gone


def test_no_new_or_renamed_setting_brings_the_switch_with_it():
    from apps.core.models import Setting
    from apps.core.services.door import Refused
    actor = Actor(user=_person('sales', is_superuser=True), kind='user', source='test')
    on = {'sign_off': {'agents': True}}
    with pytest.raises(Refused) as refused:
        save_record(actor, {'name': 'second', 'purpose': 'wc:company_profile', 'config': on}, model_key='setting')
    assert refused.value.code == 'sign_off_by_command'
    plain_row = Setting.authorized_get_or_create(purpose='wc:system', name='zz', defaults={'config': on})[0]
    with pytest.raises(Refused) as refused:
        save_record(actor, {'id': plain_row.pk, 'purpose': 'wc:company_profile'}, model_key='setting')
    assert refused.value.code == 'sign_off_by_command'
    assert Setting.objects.filter(purpose='wc:company_profile').count() == 1


def test_the_switch_writes_only_its_own_value(bill):
    from apps.core.models import Setting
    company = _company()
    stale = {**company.config, 'system_admin': {'id': 999999999, 'name': 'Gone'}}
    Setting.objects.filter(pk=company.pk).update(config=stale)
    assert _ok(_switch(bill, True)) == {'agents': True}
    after = _company()
    assert after.config == {**stale, 'sign_off': {'agents': True}} and after.version > company.version


# ── who answered is the server's to say ──

def test_a_save_does_not_say_who_answered(bill, job):
    clerk = _person('admin', attention='Clerk')
    entry = QuestionAnswer.objects.create(purpose='checklist', question='Bolts tight?', status='open',
                                          parent_model='action', parent_id=job.pk)
    forged = {'id': bill.pk, 'email': bill.email, 'dt': 1}
    for body in ({'answer': 'Yes', 'answered_by': forged}, {'answered_by': forged}, {'answered_by.email': bill.email},
                 {'answered_by': {'mode': 'update', 'value': forged}}):
        assert _patch(clerk, entry, **body).status_code == 200, body
        entry.refresh_from_db()
        assert entry.answer == 'Yes' and entry.answered_by['id'] == clerk.pk, body
        assert entry.answered_by['email'] == clerk.email
    _ok(_sign(clerk, job))
    signed = QuestionAnswer.objects.get(purpose='signoff').config['signoff']['entries']
    assert [e['answered_by']['email'] for e in signed] == [clerk.email]


def test_a_new_entry_with_an_answer_names_the_login_that_saved_it(bill):
    clerk = _person('admin')
    made = save_record(Actor(user=clerk, kind='user', source='test'), {
        'purpose': 'checklist', 'question': 'Bolts tight?', 'answer': 'Yes', 'status': 'open',
        'answered_by': {'id': bill.pk, 'email': bill.email}}, model_key='question_answer').obj
    assert made.answered_by['id'] == clerk.pk
    blank = save_record(Actor(user=clerk, kind='user', source='test'), {
        'purpose': 'checklist', 'question': 'Panel clean?', 'status': 'open',
        'answered_by': {'id': bill.pk, 'email': bill.email}}, model_key='question_answer').obj
    assert not blank.answered_by


# ── sets an earlier version made (migration 0015) ──

def _upgrade():
    import importlib
    from django.apps import apps
    importlib.import_module('apps.docs.migrations.0015_checklist_purposes').forward(apps, None)


def _old_set(name, questions, **fields):
    """A set as the earlier version stored it: written past the door, known by a keyword."""
    doc = Document.objects.create(name=name, status='active', config={'pass_threshold': 100, 'questions': questions}, **fields)
    Document.objects.filter(pk=doc.pk).update(purpose='', refs={'keywords': ['qa_template']})
    return doc


def test_an_old_set_is_upgraded_once_and_is_asked_tallied_and_saved(bill, job, capsys, demo_data):
    from apps.docs.management.commands.seed_qa_templates import TEMPLATES
    QuestionAnswer.objects.create(question='Of old', question_id=700, answer_ids=[900], purpose='checklist')
    shipped = _old_set('Receiving Inspection', [
        {'id': 'RCV-1', 'question': 'PO number matches packing slip?', 'sequence': 1, 'type': 'select',
         'answers': [{'id': 'RCV-1-1', 'answer': 'Yes'}, {'id': 'RCV-1-2', 'answer': 'No'}]},
        {'id': 'RCV-3', 'question': 'Packaging intact?', 'sequence': 3, 'type': 'select', 'photo_required': True,
         'color': 'red', 'answers': [{'id': 'RCV-3-1', 'answer': 'Yes'}, {'id': 'RCV-3-2', 'answer': 'Minor damage'}]},
        {'id': 'RCV-7', 'question': 'Notes', 'sequence': 7, 'type': 'text', 'answers': []}], ida='qa-receiving')
    own = _old_set('Pre-op', [{'id': 41, 'question': 'Brakes hold?', 'answers': [{'id': 88, 'answer': 'yes'}, 'No'],
                              'require_image': False, 'sequence': 'first'}, {'question': '  '}])
    _upgrade()
    said = capsys.readouterr().out
    assert 'color' in said and 'sequence' in said and 'no words' in said
    after = {d.pk: Document.objects.get(pk=d.pk) for d in (shipped, own)}
    one, two, three = after[shipped.pk].config['questions']
    assert all(isinstance(q['id'], int) and q['uuid'] and q['rev'] == 1 for q in (one, two, three))
    assert two['require_image'] is True and 'photo_required' not in two and 'answers' not in two
    assert min(q['id'] for q in (one, two, three)) > 700
    listed = checklists.standard_answers()
    assert [listed[i]['answer'] for i in one['answer_ids']] == ['Yes', 'No'] and min(listed) > 900
    brakes, = after[own.pk].config['questions']
    assert brakes['id'] == 41 and brakes['answer_ids'] == one['answer_ids']       # one answer, one id

    whole = lambda: list(Document.objects.order_by('pk').values_list('pk', 'purpose', 'config'))
    first, counted = whole(), checklists.counters().config
    _upgrade()
    assert whole() == first and checklists.counters().config == counted

    _ask(bill, job, shipped)
    _ok(_answer(bill, _round(job)[0], answer_ids=[one['answer_ids'][0]]))
    told = _ok(_post(bill, f'document/{shipped.pk}/tally'))
    assert one['id'] in [q['question_id'] for q in told['questions']]
    again = _save_set(after[shipped.pk].config['questions'], pk=shipped.pk, name='Receiving Inspection')
    assert [q['id'] for q in again.config['questions']] == [one['id'], two['id'], three['id']]
    call_command('seed_qa_templates', force=True)            # the shipped words, on the same ids
    seeded = {q['uuid']: q['id'] for q in Document.objects.get(ida='qa-receiving').config['questions']}
    assert seeded[one['uuid']] == one['id'] and seeded[two['uuid']] == two['id']
    assert len(next(t for t in TEMPLATES if t['ida'] == 'qa-receiving')['config']['questions']) == len(seeded)


def test_a_set_without_ids_is_refused_with_what_to_do(bill, job):
    doc = Document.objects.create(name='From a file', status='active', purpose='checklist', config={
        'questions': [{'id': 'X-1', 'question': 'Level?'}]})
    for path in (f'action/{job.pk}/ask_set', f'document/{doc.pk}/tally'):
        _refused(_post(bill, path, document_id=doc.pk), 409, 'set_has_no_ids')


def test_the_printed_signoff_is_what_was_signed_and_says_when_its_copy_was_changed(bill, job, the_set):
    from apps.core.models import Report
    from apps.core.services.render_report import render_report
    Report.objects.get_or_create(name='Checklist Signoff', target_model='question_answer',
                                 defaults={'output_type': 'print', 'config': {'template': 'checklist_signoff'}})
    _ask(bill, job, the_set)
    first = _round(job)[0]
    _ok(_post(bill, f'question_answer/{first.pk}/answer', text='Plumb <b>now</b>'))
    signed = _ok(_post(bill, f'action/{job.pk}/sign_off', document_id=the_set.pk, round=1, for_name='Ann Executive',
                       note='by phone'))

    def page():
        return render_report('Checklist Signoff', 'question_answer', signed['signoff_id'], fmt='html',
                             actor=Actor(user=bill, kind='user', source='test'))['html']
    html = page()
    assert 'agent login' not in html
    for words in ('Is the column plumb?', 'Plumb &lt;b&gt;now&lt;/b&gt;', 'Ann Executive', 'by phone', '1 answered, 1 open',
                  'This is what was signed'):
        assert words in html, words
    row = QuestionAnswer.objects.get(pk=signed['signoff_id'])
    row.config['signoff']['entries'][0]['answer'] = 'No'
    row.config['signoff']['by_agent'] = True
    QuestionAnswer.objects.filter(pk=row.pk).update(config=row.config)
    assert 'NOT WHAT WAS SIGNED' in page() and f'Bill (an agent login, {bill.email})' in page()
