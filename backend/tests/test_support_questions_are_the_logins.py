"""Who asked, answered and escalated a support question is the login (L7b-042), and the question is written
through the door as that person (L7b-041)."""
import pytest
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.docs.models import Document
from tests.utils import sign_in

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _shipped_roles(db):
    from apps.core.services import access
    call_command('seed_freshstart', verbosity=0)
    call_command('unpack_init_bundle', verbosity=0)
    access.clear_cache()
    yield
    access.clear_cache()


def _person(role, name):
    return Contact.objects.create(email=f'{name.lower()}@example.test', role=role, name_first=name, name_last='Oak',
                                  security_level=1)


def _run(person, action, **params):
    return sign_in(APIClient(), person).post('/wcapi/_manage/', {'action': action, 'params': params}, format='json')


def test_the_names_come_from_the_login_and_the_saves_are_the_persons():
    asker, helper = _person('sales', 'Ann'), _person('support', 'Cy')
    asked = _run(asker, 'ask_support_qa', question='How do I void an invoice?', asked_by='Bill James')
    assert asked.status_code == 200, asked.content
    doc = Document.objects.get(pk=asked.json()['data']['id'])
    assert doc.config['asked_by'] == 'Ann Oak' and doc.status == 'draft'
    assert doc.metadata['history']['created']['contact_id'] == asker.pk

    answered = _run(helper, 'answer_support_qa', document_id=doc.pk, answer='Post a credit memo.', answered_by='Bill James')
    assert answered.status_code == 200, answered.content
    version = doc.version
    doc.refresh_from_db()
    assert (doc.config['answered_by'], doc.status, doc.body) == ('Cy Oak', 'published', 'Post a credit memo.')
    assert doc.config['asked_by'] == 'Ann Oak' and doc.version > version
    assert doc.metadata['history']['modified']['contact_id'] == helper.pk

    for _ in range(3):
        scored = _run(helper, 'score_support_qa', document_id=doc.pk, score=1)
    assert scored.json()['data'] == {'id': doc.pk, 'score_avg': 1.0, 'score_count': 3, 'status': 'needs-review'}


def test_an_escalation_names_the_login_by_id(monkeypatch):
    from apps.ai_assistant.services import support_qa
    monkeypatch.setattr(support_qa, 'post_qa_to_wchq', lambda params: {'ok': False})
    helper = _person('support', 'Cy')
    doc = Document.objects.create(name='Why?', purpose='support-qa', status='draft', security_level=1,
                                  config={'source': 'user'})
    for reason in ('first', 'second'):
        done = _run(helper, 'escalate_support_qa', document_id=doc.pk, reason=reason, escalated_by='Bill James')
        assert done.status_code == 200, done.content
    doc.refresh_from_db()
    assert [(e['agent'], e['reason'], e['wchq_posted']) for e in doc.config['escalation_chain']] == [
        (f'contact {helper.pk}', 'first', False), (f'contact {helper.pk}', 'second', False)]


def test_a_rep_may_ask_and_not_answer():
    rep = _person('rep', 'Rae')
    asked = _run(rep, 'ask_support_qa', question='Where is my commission?')
    assert asked.status_code == 200, asked.content
    pk = asked.json()['data']['id']
    assert Document.objects.get(pk=pk).config['asked_by'] == 'Rae Oak'
    assert _run(rep, 'answer_support_qa', document_id=pk, answer='Here').status_code == 403


def test_another_document_is_not_answered_as_a_question():
    page = Document.objects.create(name='Terms', body='As agreed', status='published', security_level=1)
    assert _run(_person('support', 'Cy'), 'answer_support_qa', document_id=page.pk, answer='x').status_code == 400
    page.refresh_from_db()
    assert page.body == 'As agreed'
