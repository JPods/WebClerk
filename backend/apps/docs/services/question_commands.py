"""Commands on a question one person or agent asks another (question_answer, purpose 'question').

Bill, 2026-12-04: every question has a number and is answered by it ("Q12: ..."); each one
carries the best guess of whoever has one; the answers are "a record of our learning that needs
to be searchable".

    question_answer~guess      {text, confidence?}   my best guess, before the answer. One a person;
                                                     never changed.
    question_answer~answer     {text}                the one asked answers, in their words. The
                                                     question is complete. A checklist entry takes
                                                     {answer_ids?, text?} (checklists.py).
    question_answer~score      {contact_id, score}   the guess by that contact marked hit, part or
                                                     miss against the answer.
    question_answer~to_action  {}                    the work the question needs: an Action, linked
                                                     both ways. The question stays a question.

The record's fields hold the question and the final answer. What led to it is one object,
config.background (Bill, 2026-12-04: "These should be an object in .metadata or .config to
provide background on the final answer"): {"guesses": [{id, by, text, confidence, dt, score}]}.
The Action is the standard link, refs.links.action. config, not metadata: metadata is the
envelope every record has (audit, health); config is what this kind of record keeps.

A question may stay open with no answer. Guessing is closed once it is answered, so no guess is
written with the answer in view.
"""
from __future__ import annotations

from typing import Any, Dict

QUESTION = 'question'
SCORES = ('hit', 'part', 'miss')
CONFIDENCE = ('', 'confident', 'unsure', 'guessing')
GUESS_MAX = 1000


def _now_ms() -> int:
    from django.utils import timezone
    return int(timezone.now().timestamp() * 1000)


def stamp(user) -> dict:
    return {'id': user.pk, 'email': getattr(user, 'email', '') or '', 'dt': _now_ms()}


def _name(user) -> str:
    return (getattr(user, 'attention', '') or ' '.join(x for x in (user.name_first, user.name_last) if x)
            or user.email or f'contact {user.pk}')


def guesses_of(obj) -> list:
    config = obj.config if isinstance(obj.config, dict) else {}
    return [dict(g) for g in ((config.get('background') or {}).get('guesses') or [])]


def _keep(obj, guesses: list) -> None:
    config = dict(obj.config) if isinstance(obj.config, dict) else {}
    config['background'] = {**(config.get('background') or {}), 'guesses': guesses}
    obj.config = config
    obj.save(update_fields=['config'])


def _question(ctx):
    from apps.core.services.door import Refused
    obj = ctx.obj
    if obj.purpose != QUESTION:
        raise Refused(409, 'not_a_question',
                      f"This is a {obj.purpose or 'checklist'} entry, not a question put to someone. "
                      "Set its purpose to 'question' first.", {'purpose': obj.purpose})
    return obj, _person(ctx)


def _person(ctx):
    from apps.core.services.door import Refused
    user = getattr(ctx.actor, 'user', None)
    if user is None or not getattr(user, 'pk', None):
        raise Refused(403, 'person_required', 'A person or an agent with a login does this.')
    return user


def guess(ctx) -> Dict[str, Any]:
    """Add my best guess to the question. One a person, before the answer, never changed."""
    from apps.core.services.door import Refused
    obj, user = _question(ctx)
    data = ctx.data or {}
    text = str(data.get('text') or '').strip()
    confidence = str(data.get('confidence') or '').strip().lower()
    if not text:
        raise Refused(400, 'text_required', 'Say what you think the answer is: "text".')
    if len(text) > GUESS_MAX:
        raise Refused(400, 'text_too_long', f'A guess is at most {GUESS_MAX} characters.', {'max': GUESS_MAX})
    if confidence not in CONFIDENCE:
        raise Refused(400, 'confidence_not_listed', 'confidence is confident, unsure or guessing.',
                      {'confidence': list(CONFIDENCE[1:])})
    if obj.status == 'complete' or (obj.answer or '').strip():
        raise Refused(409, 'answered', f'Q{obj.pk} is answered. A guess is made before the answer, not after.')
    guesses = guesses_of(obj)
    if any(g.get('id') == user.pk for g in guesses):
        raise Refused(409, 'already_guessed', f'You have guessed on Q{obj.pk}. A guess is not changed.')
    entry = {'id': user.pk, 'by': _name(user), 'text': text, 'confidence': confidence, 'dt': _now_ms(), 'score': ''}
    guesses.append(entry)
    _keep(obj, guesses)
    return {'id': obj.pk, 'number': f'Q{obj.pk}', 'guesses': len(guesses), 'guess': entry,
            'process_note': f'question_answer~guess by {entry["by"]}'}


def answer(ctx) -> Dict[str, Any]:
    """The one the question is put to answers it, in their words. It is then complete."""
    from apps.core.services.door import Refused
    if ctx.obj.purpose != QUESTION:
        from .checklists import answer_entry
        user = _person(ctx)
        answer_entry(ctx.obj, user, ctx.data or {})
        return {'number': f'Q{ctx.obj.pk}', 'to_score': 0,
                'process_note': f'question_answer~answer by {_name(user)}: {ctx.obj.answer}'}
    obj, user = _question(ctx)
    text = str((ctx.data or {}).get('text') or '').strip()
    if not text:
        raise Refused(400, 'text_required', 'Give the answer: "text".')
    if obj.status == 'complete' and (obj.answer or '').strip():
        raise Refused(409, 'answered', f'Q{obj.pk} is already answered.')
    asked = [p.get('id') for p in (obj.put_to or []) if isinstance(p, dict)]
    if asked and user.pk not in asked:
        raise Refused(403, 'not_put_to_you',
                      f'Q{obj.pk} is put to someone else. You may add a guess (question_answer~guess).',
                      {'put_to': asked})
    obj.answer = text
    obj.answered_by = stamp(user)
    obj.status = 'complete'
    obj.save()
    return {'id': obj.pk, 'number': f'Q{obj.pk}', 'status': obj.status, 'to_score': len(guesses_of(obj)),
            'process_note': f'question_answer~answer by {_name(user)}'}


def score(ctx) -> Dict[str, Any]:
    """Mark one guess against the answer: hit, part or miss."""
    from apps.core.services.door import Refused
    obj, _user = _question(ctx)
    data = ctx.data or {}
    mark = str(data.get('score') or '').strip().lower()
    if mark not in SCORES:
        raise Refused(400, 'score_not_listed', 'score is hit, part or miss.', {'scores': list(SCORES)})
    if not (obj.answer or '').strip():
        raise Refused(409, 'not_answered', f'Q{obj.pk} has no answer yet. A guess is scored against the answer.')
    guesses = guesses_of(obj)
    try:
        who = int(data.get('contact_id'))
    except (TypeError, ValueError):
        who = None
    found = next((g for g in guesses if g.get('id') == who), None)
    if found is None:
        raise Refused(404, 'no_such_guess', 'Name whose guess: "contact_id" is the contact who guessed.',
                      {'guessed': [g.get('id') for g in guesses]})
    found['score'] = mark
    _keep(obj, guesses)
    return {'id': obj.pk, 'number': f'Q{obj.pk}', 'guess': found,
            'process_note': f"question_answer~score: {found.get('by')} {mark}"}


def to_action(ctx) -> Dict[str, Any]:
    """Make the Action for the work this question needs, linked both ways."""
    from apps.core.models.action import Action
    from apps.core.services.door import Refused
    from apps.core.services.save import save_record
    from common.denorm_registry import link_entry
    obj, user = _question(ctx)
    refs = dict(obj.refs) if isinstance(obj.refs, dict) else {}
    links = dict(refs.get('links') or {})
    if links.get('action'):
        raise Refused(409, 'action_exists', f"Q{obj.pk} already has Action {links['action'][0].get('id')}.",
                      {'action_id': links['action'][0].get('id')})
    title = f'Q{obj.pk}: ' + ' '.join((obj.question or '').split())
    made = save_record(ctx.actor, {
        'status': 'open', 'priority': 2, 'action': {'en': title[:200]},
        'description': {'en': (obj.question or '') + (f'\n\nAnswer: {obj.answer}' if obj.answer else '')},
        'assigned_to': [{'id': user.pk}],
        'refs': {'links': {'question_answer': [{'id': obj.pk}]}}}, model_key='action')
    action = Action.objects.get(pk=made.obj_id)
    links['action'] = [link_entry(action, 'action')]
    refs['links'] = links
    obj.refs = refs
    obj.save(update_fields=['refs'])
    return {'id': obj.pk, 'number': f'Q{obj.pk}', 'action_id': action.pk,
            'process_note': f'question_answer~to_action: Action {action.pk}'}


def register() -> None:
    from apps.core.services.verbs import register_command
    guessed = {'guess': 'config.background.guesses'}
    register_command('question_answer', 'guess', guess, says=('number', 'guesses'), shows=guessed)
    register_command('question_answer', 'answer', answer, says=('number', 'to_score'))
    register_command('question_answer', 'score', score, says=('number',), shows=guessed)
    register_command('question_answer', 'to_action', to_action, says=('number', 'action_id'), posts=('action', 'contact'))
