"""A rep asks, answers and signs off a checklist on a quote or order they are the rep on, before and after its
invoice, and reaches no other record's (Q744, Bill 2026-12-27)."""
import copy
import importlib
import json

import pytest

from apps.core.models import Action, Setting
from apps.core.services import access
from apps.docs.models import Document, QuestionAnswer
from apps.docs.services import checklists
from apps.orgs.models import OrgBase
from apps.transactions.models import Invoice, Order, Quote
from tests.command_roles import login, rep_of, result, run, shipped_access  # noqa: F401  the fixture
from tests.shipped_reports import BACKEND
from tests.test_checklists import _save_set

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('shipped_access')]
KINDS = {'quote': Quote, 'order': Order}
SEEN = {'security_level': 1}


@pytest.fixture
def the_set():
    return _save_set([{'question': 'Is the column plumb?', 'answers': ['Yes', 'No']},
                      {'question': 'Is the panel sound?', 'answers': ['Yes', 'Damaged']}])


@pytest.fixture
def desk():
    customer = OrgBase.objects.create(org_type='customer', company='Mine Co', **SEEN)
    person, client = rep_of(customer)
    other = OrgBase.objects.create(org_type='rep', company='Other Rep', **SEEN)
    return {'person': person, 'client': client, 'mine': person.rep_id, 'other': other.pk, 'customer': customer,
            'sales': login('sales')[1]}


def _document(desk, kind, rep='mine'):
    return KINDS[kind].objects.create(customer_id=desk['customer'].pk, rep_id=desk[rep], **SEEN)


def _entries(kind, doc, purpose='checklist'):
    return QuestionAnswer.objects.filter(parent_model=kind, parent_id=doc.pk, purpose=purpose).order_by('round', 'sequence')


def _listed(client, model='question_answer', **filters):
    answer = client.get(f'/wcapi/{model}/', filters)
    return ((answer.json().get('data') or {}).get('results') or []) if answer.status_code == 200 else []


def _refused(answer, *codes):
    assert answer.status_code in (403, 404), answer.content
    assert not codes or answer.json()['error']['code'] in codes, answer.content


@pytest.mark.parametrize('kind', list(KINDS))
def test_a_rep_asks_answers_signs_and_corrects_on_their_document(desk, the_set, kind):
    client, doc = desk['client'], _document(desk, kind)
    assert [s['id'] for s in _listed(client, 'document', purpose='checklist', is_active='true')] == [the_set.pk]
    assert result(run(client, kind, doc.pk, 'ask_set', {'document_id': the_set.pk}))['asked'] == 2
    rows = _listed(client, parent_model=kind, parent_id=doc.pk)
    assert [r['question'] for r in rows] == ['Is the column plumb?', 'Is the panel sound?']
    offered = rows[0]['config']['checklist']['answers']
    result(run(client, 'question_answer', rows[0]['id'], 'answer', {'answer_ids': [offered[0]['id']]}))
    signed = result(run(client, kind, doc.pk, 'sign_off', {'document_id': the_set.pk, 'for_name': 'The buyer'}))
    assert (signed['answered'], signed['open']) == (1, 1)
    first, signoff = _entries(kind, doc).first(), _entries(kind, doc, 'signoff').get()
    assert first.answer == 'Yes' and first.answered_by['id'] == signoff.answered_by['id'] == desk['person'].pk
    assert client.get(f'/wcapi/question_answer/{signoff.pk}/').json()['data']['record']['config']['signoff']['for_name'] == 'The buyer'
    again = run(client, 'question_answer', first.pk, 'answer', {'text': 'No'})
    assert again.status_code == 409 and again.json()['error']['code'] == 'signed_off'
    assert result(run(client, kind, doc.pk, 'ask_set', {'document_id': the_set.pk, 'corrects': 1}))['round'] == 2


def test_the_checklist_goes_on_after_the_invoice_as_it_does_for_sales(desk, the_set):
    client, order = desk['client'], _document(desk, 'order')
    Invoice.objects.create(parent_model='order', parent_id=order.pk, customer_id=desk['customer'].pk,
                           rep_id=desk['mine'], **SEEN)
    told = client.get(f'/wcapi/order/{order.pk}/').json()['data']
    assert (told['may_edit'], told['may_checklist']) == (False, True)
    result(run(client, 'order', order.pk, 'ask_set', {'document_id': the_set.pk}))
    entry, = _listed(client, parent_model='order', parent_id=order.pk)[:1]
    result(run(client, 'question_answer', entry['id'], 'answer', {'text': 'Yes'}))
    result(run(client, 'order', order.pk, 'sign_off', {'document_id': the_set.pk}))
    _refused(run(client, 'order', order.pk, 'lock', {'reason': 'x'}), 'order_has_invoices')      # its own editing has ended


@pytest.mark.parametrize('kind', list(KINDS))
def test_a_customers_document_another_rep_has_is_seen_and_its_checklist_is_not(desk, the_set, kind):
    client, doc = desk['client'], _document(desk, kind, 'other')
    told = client.get(f'/wcapi/{kind}/{doc.pk}/').json()['data']
    assert told['record']['id'] == doc.pk and told['may_checklist'] is False
    result(run(desk['sales'], kind, doc.pk, 'ask_set', {'document_id': the_set.pk}))
    for verb in checklists.COMMANDS:
        _refused(run(client, kind, doc.pk, verb, {'document_id': the_set.pk}), 'edit_filter_denied')
    entry = _entries(kind, doc).first()
    assert not _listed(client, parent_model=kind, parent_id=doc.pk) and not _listed(client)
    assert client.get(f'/wcapi/question_answer/{entry.pk}/').json()['data']['record'] is None
    _refused(run(client, 'question_answer', entry.pk, 'answer', {'text': 'Yes'}), 'not_found')
    assert _entries(kind, doc).count() == 2 and not _entries(kind, doc, 'signoff').exists()


def test_no_other_record_takes_a_reps_checklist_though_they_edit_it(desk, the_set):
    client, person, customer = desk['client'], desk['person'], desk['customer']
    from apps.core.models import Contact
    contact = Contact.objects.create(email='buyer@example.com', customer_id=customer.pk, **SEEN)
    action = Action.objects.create(action={'en': 'Call'}, status='open', refs={'links': {'contact': [{'id': person.pk}]}}, **SEEN)
    invoice = Invoice.objects.create(customer_id=customer.pk, rep_id=desk['mine'], **SEEN)
    for model, row in {'customer': customer, 'contact': contact, 'action': action, 'invoice': invoice}.items():
        assert client.get(f'/wcapi/{model}/{row.pk}/').json()['data']['may_checklist'] is False, model
        for verb in checklists.COMMANDS:
            _refused(run(client, model, row.pk, verb, {'document_id': the_set.pk}), 'edit_not_permitted')
        result(run(desk['sales'], model, row.pk, 'ask_set', {'document_id': the_set.pk}))
        entry = QuestionAnswer.objects.get(parent_model=model, parent_id=row.pk, sequence=1)
        _refused(run(client, 'question_answer', entry.pk, 'answer', {'text': 'Yes'}), 'not_found')
    assert not _listed(client) and not QuestionAnswer.objects.filter(purpose='signoff').exists()


def test_a_rep_answers_an_entry_and_writes_no_other_question(desk, the_set):
    client, order = desk['client'], _document(desk, 'order')
    result(run(client, 'order', order.pk, 'ask_set', {'document_id': the_set.pk}))
    entry = _entries('order', order).first()
    asked = QuestionAnswer.objects.create(purpose='question', question='Shall we discount?', parent_model='order',
                                          parent_id=order.pk, status='open', **SEEN)
    assert client.get(f'/wcapi/question_answer/{entry.pk}/').json()['data']['may_edit'] is False
    _refused(run(client, 'question_answer', asked.pk, 'answer', {'text': 'Yes'}), 'not_found')
    for verb in ('guess', 'score', 'to_action'):
        _refused(run(client, 'question_answer', entry.pk, verb, {'text': 'Yes'}), 'edit_not_permitted')
    _refused(client.put(f'/wcapi/question_answer/{entry.pk}/', {'version': entry.version, 'answer': 'Mine'}, format='json'))
    _refused(client.delete(f'/wcapi/question_answer/{entry.pk}/'))
    before = QuestionAnswer.objects.count()
    for body in ({}, {'_parent': {'model': 'order', 'id': order.pk}}):
        _refused(client.post('/wcapi/question_answer/', body, format='json'), 'create_not_permitted')
    assert QuestionAnswer.objects.count() == before
    entry.refresh_from_db()
    assert not entry.answer and entry.status == 'open'


def test_a_rep_reads_the_checklists_there_are_and_no_other_document(desk, the_set):
    client = desk['client']
    paper = Document.objects.create(name='Margin plan', purpose='', status='active', **SEEN)
    assert [d['id'] for d in _listed(client, 'document')] == [the_set.pk]
    assert client.get(f'/wcapi/document/{paper.pk}/').json()['data']['record'] is None
    for verb in ('tally', 'share', 'shares'):
        _refused(run(client, 'document', the_set.pk, verb))
    was = Document.objects.filter(pk=the_set.pk).values('name', 'config', 'status', 'purpose').get()
    client.put(f'/wcapi/document/{the_set.pk}/', {'version': the_set.version, 'name': 'Mine', 'config': {'questions': []}}, format='json')
    assert Document.objects.filter(pk=the_set.pk).values('name', 'config', 'status', 'purpose').get() == was
    _refused(client.post('/wcapi/document/', {}, format='json'))
    _refused(client.delete(f'/wcapi/document/{the_set.pk}/'))


@pytest.mark.parametrize('name', ('init-bundle.json', 'settings-bundle.json', 'demo-bundle.json', '../settings-bundle.json'))
def test_every_shipped_file_carries_the_reps_checklist_blocks(name):
    held = {s['parent_model']: s['config']['access']['roles']['rep'] for s in json.loads((BACKEND / name).read_text())['settings']
            if s['purpose'] == 'wc:model' and s.get('parent_model') in access.REP_CHECKLIST_BLOCKS}
    assert held == access.REP_CHECKLIST_BLOCKS


def test_the_migration_adds_the_blocks_and_leaves_a_companys_own(capsys):
    from django.apps import apps
    migration = importlib.import_module('apps.core.migrations.0121_rep_works_a_checklist_on_their_documents')
    assert migration.BLOCKS == access.REP_CHECKLIST_BLOCKS
    old = {'view': ['id', 'answer'], 'edit': [], 'create': False, 'delete': False}
    own = {'view': ['id'], 'edit': [], 'scope': {'round': 1}, 'create': False}
    for key, block in access.REP_CHECKLIST_BLOCKS.items():
        setting = Setting.objects.get(purpose='wc:model', parent_model=key)
        for held, wanted in ((None, block), (old, block), ({**old, 'scope': block['scope']}, block), (block, block), (own, own)):
            config = copy.deepcopy(setting.config)
            config['access']['roles'].pop('rep', None)
            if held is not None:
                config['access']['roles']['rep'] = held
            Setting.objects.filter(pk=setting.pk).update(config=config)
            for _twice in range(2):
                migration.forward(apps, None)
                assert Setting.objects.get(pk=setting.pk).config['access']['roles']['rep'] == wanted
        assert f"{key}: the company's own rep block is left alone" in capsys.readouterr().out
    assert migration.with_the_block('document', {}) == {}
    access.clear_cache()
