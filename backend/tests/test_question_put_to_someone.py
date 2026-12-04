"""A question one person or agent asks another (question_answer, purpose 'question').

Bill, 2026-12-04: every question has a number and is answered by it; each carries the best guess
of whoever has one, written before the answer and scored after; a question may stay open.
"""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.docs.models import QuestionAnswer

pytestmark = pytest.mark.django_db


def _person(role='admin', **fields):
    import uuid
    return Contact.objects.create(email=f'{role}-{uuid.uuid4().hex[:8]}@example.com', role=role, **fields)


def _as(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _do(user, question, verb, **body):
    return _as(user).post(f'/wcapi/question_answer/{question.pk}/{verb}/', body, format='json')


def _result(response):
    assert response.status_code == 200, response.content
    return response.json()['data']['result']


@pytest.fixture
def people():
    return {'bill': _person(attention='Bill'), 'alice': _person('agent', attention='Alice'),
            'clerk': _person(attention='Clerk')}


@pytest.fixture
def question(people):
    """Alice asks Bill, through the door."""
    client = _as(people['alice'])
    made = client.post('/wcapi/question_answer/', {}, format='json').json()['data']
    saved = client.patch(f"/wcapi/question_answer/{made['id']}/", {
        'version': made['record']['version'], 'purpose': 'question', 'importance': 3,
        'question': 'Should admin logins be left out of email password reset?',
        'put_to': [{'id': people['bill'].pk}]}, format='json')
    assert saved.status_code == 200, saved.content
    return QuestionAnswer.objects.get(pk=made['id'])


def test_asking_stamps_who_asked_and_leaves_it_open(question, people):
    assert question.asked_by['id'] == people['alice'].pk and question.status == 'open'
    assert question.importance == 3 and not question.answer
    assert [p['id'] for p in question.put_to] == [people['bill'].pk]


def test_a_guess_is_made_once_before_the_answer_and_not_by_a_save(question, people):
    made = _result(_do(people['alice'], question, 'guess', text='Leave both out.', confidence='confident'))
    assert made['number'] == f'Q{question.pk}' and made['guess']['by'] == 'Alice' and made['guess']['score'] == ''
    assert _do(people['alice'], question, 'guess', text='Changed my mind.').status_code == 409
    assert _do(people['clerk'], question, 'guess', text=' ').status_code == 400
    assert _do(people['clerk'], question, 'guess', text='Keep them.', confidence='certain').status_code == 400
    question.refresh_from_db()
    rewrite = _as(people['alice']).patch(f'/wcapi/question_answer/{question.pk}/', {
        'version': question.version, 'config': {'background': {'guesses': []}}}, format='json')
    assert rewrite.status_code == 400 and 'background_by_command' in str(rewrite.content)
    question.refresh_from_db()
    assert [g['text'] for g in question.config['background']['guesses']] == ['Leave both out.']
    # A form that sends the background back as it read it is not refused.
    same = _as(people['alice']).patch(f'/wcapi/question_answer/{question.pk}/', {
        'version': question.version, 'importance': 2, 'config': question.config}, format='json')
    assert same.status_code == 200, same.content


def test_only_the_one_asked_answers_and_then_guessing_is_closed(question, people):
    _result(_do(people['alice'], question, 'guess', text='Leave both out.'))
    other = _do(people['clerk'], question, 'answer', text='Keep them.')
    assert other.status_code == 403 and 'not_put_to_you' in str(other.content)
    long_answer = 'Leave superuser out. ' * 60
    done = _result(_do(people['bill'], question, 'answer', text=long_answer))
    assert done['status'] == 'complete' and done['to_score'] == 1
    question.refresh_from_db()
    assert question.answer == long_answer.strip() and len(question.answer) > 500
    assert question.answered_by['id'] == people['bill'].pk
    assert _do(people['clerk'], question, 'guess', text='Late guess.').status_code == 409
    assert _do(people['bill'], question, 'answer', text='Again.').status_code == 409


def test_a_guess_is_scored_only_against_an_answer(question, people):
    _result(_do(people['alice'], question, 'guess', text='Leave both out.'))
    early = _do(people['bill'], question, 'score', contact_id=people['alice'].pk, score='hit')
    assert early.status_code == 409 and 'not_answered' in str(early.content)
    _result(_do(people['bill'], question, 'answer', text='Leave superuser out only.'))
    assert _do(people['bill'], question, 'score', contact_id=people['alice'].pk, score='close').status_code == 400
    assert _do(people['bill'], question, 'score', contact_id=people['clerk'].pk, score='miss').status_code == 404
    marked = _result(_do(people['bill'], question, 'score', contact_id=people['alice'].pk, score='part'))
    assert marked['guess']['score'] == 'part'
    question.refresh_from_db()
    kept = question.config['background']['guesses'][0]
    assert kept['score'] == 'part' and kept['text'] == 'Leave both out.' and question.answer == 'Leave superuser out only.'


def test_a_question_put_to_no_one_is_answered_by_anyone_who_may(people):
    q = QuestionAnswer.objects.create(purpose='question', question='Who covers Friday?', status='open', security_level=1)
    assert _result(_do(people['clerk'], q, 'answer', text='I do.'))['status'] == 'complete'


def test_the_work_a_question_needs_is_a_linked_action(question, people):
    from apps.core.models.action import Action
    made = _result(_do(people['bill'], question, 'to_action'))
    action = Action.objects.get(pk=made['action_id'])
    assert action.action['en'].startswith(f'Q{question.pk}: Should admin logins')
    assert [l['id'] for l in action.refs['links']['question_answer']] == [question.pk]
    question.refresh_from_db()
    assert [l['id'] for l in question.refs['links']['action']] == [action.pk] and question.status == 'open'
    assert _do(people['bill'], question, 'to_action').status_code == 409


def test_a_checklist_entry_keeps_working_and_takes_no_guess(people):
    entry = QuestionAnswer.objects.create(purpose='checklist', question='Weight verified?', status='open',
                                          parent_model='order', parent_id=1, security_level=1)
    saved = _as(people['clerk']).patch(f'/wcapi/question_answer/{entry.pk}/', {
        'version': entry.version, 'answer': 'Verified: 45.2 lbs.', 'status': 'complete'}, format='json')
    assert saved.status_code == 200, saved.content
    entry.refresh_from_db()
    assert entry.answer == 'Verified: 45.2 lbs.' and not entry.asked_by
    refused = _do(people['clerk'], entry, 'guess', text='Yes.')
    assert refused.status_code == 409 and 'not_a_question' in str(refused.content)


def test_questions_and_answers_are_found_by_their_words(question, people):
    _result(_do(people['bill'], question, 'answer', text='Leave superuser out; an admin keeps email reset.'))
    found = _as(people['clerk']).get('/wcapi/question_answer/', {'purpose': 'question', 'status': 'complete'})
    assert question.pk in [r['id'] for r in found.json()['data']['results']]
    assert QuestionAnswer.objects.filter(search_vector='superuser').filter(pk=question.pk).exists()
