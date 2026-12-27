"""Checklists on a record: ask a set, answer it, sign it off, tally it (question_answer).

Bill, 2026-12-26: "questions and answers both have ids so we can tally across many efforts to
improve processes. This is a primary tool of Retrospection", and the checklists "will be used as
installation checklist and for signoff that actions are completed" (Q695).

    <record>~ask_set             {document_id, corrects?}   the set's questions, as a new round
    question_answer~answer       {answer_ids?, text?}       one entry answered (question_commands.py)
    <record>~sign_off            {document_id?, round?, for_name?, for_id?, note?}
    document~tally               {question_id?, parent_model?, parent_id?, by?, rounds?}

A **set** is a Document with purpose ``checklist``: ``config.questions[]``, each question with
its ``id``, ``uuid``, ``rev`` and the ``answer_ids`` it offers. The **standard answers** are one
Document, purpose ``standard-answers``: ``config.answers[]``. "Damaged" is one answer wherever it is
offered, so it tallies across questions.

Ids are given here, when a set is saved by any path (``DocumentBehaviour.before_save``). An id is
never given twice and keeps its meaning: new words raise ``rev``, and what a set no longer lists
stays, inactive, so an old tally can still be read.

A **round** is one asking of a set on a record: 1, 2, 3. A repeat is a new round and counts. A
signed round is not changed; a round that ``corrects`` it takes its place in the tally.

Who signs is the company's to decide (Bill, Q697: "companies are responsible to buiild and enforce
ethical practices"). The signoff says which login signed and whom they signed for. An agent login
asks, answers and comments; it signs only when the company has turned that on:

    setting~agent_sign_off       {on}    the company profile's config.sign_off.agents; owner and admin
"""
from __future__ import annotations

import hashlib
import json
import uuid as uuid_lib
from collections import Counter
from typing import Any, Dict, List, Optional

from django.db import connection

from apps.core.services.company_profile import agents_may_sign_off

#: What a Document is, in its ``purpose``. Not a keyword: a save writes refs.keywords anew.
TEMPLATE = 'checklist'
ANSWERS = 'standard-answers'
CHECKLIST = 'checklist'
SIGNOFF = 'signoff'
#: The records that carry a checklist.
PARENTS = ('quote', 'order', 'invoice', 'purchase', 'receipt', 'workorder', 'project', 'action',
           'customer', 'vendor', 'contact', 'item', 'serial')
#: The commands on such a record. They write its checklist and none of its own fields, so they go on
#: where its own editing has stopped: a locked document (document_lock), an order with an invoice (role_filter).
COMMANDS = ('ask_set', 'sign_off')
#: One key for the transaction lock that sets are saved under: two saved at once would each add
#: the same new standard answer.
_LOCK = 7_126_950_001
#: What a tally may be split by, and the field of the entry it shows: a role that does not read the
#: field does not get the split.
TALLY_BY = {'document': 'document_id', 'round': 'round', 'parent': 'parent_id', 'person': 'answered_by',
            'month': 'dt_completed'}


def _refuse(status: int, code: str, message: str, details=None):
    from apps.core.services.door import Refused
    raise Refused(status, code, message, details)


def plain(words) -> str:
    """The form two answers are compared in: 'yes ' and 'Yes' are one answer."""
    return ' '.join(str(words or '').split()).casefold()


def answer_uuid(words: str) -> str:
    """The same words are the same answer in every company, so their uuid is made from them."""
    return str(uuid_lib.uuid5(uuid_lib.NAMESPACE_URL, f'webclerk:answer:{plain(words)}'))


# ── ids ───────────────────────────────────────────────────────────────

def counters():
    from apps.core.models import Setting
    return Setting.authorized_get_or_create(
        purpose='wc:qa_counters',
        defaults={'name': 'counters', 'parent_model': 'question_answer', 'role': 'all',
                  'config': {'question_max': 0, 'answer_max': 0}, 'is_active': True})[0]


def allocate_ids(kind: str, count: int) -> List[int]:
    """The next ``count`` ids (kind 'question' | 'answer'), in one UPDATE ... RETURNING. A save that
    then fails leaves a gap: ids are unique, not dense."""
    if count < 1:
        return []
    counters()
    key = f'{kind}_max'
    with connection.cursor() as cur:
        cur.execute(
            "UPDATE settings SET config = jsonb_set(coalesce(config, '{}'::jsonb), %s, "
            "to_jsonb(coalesce((config->>%s)::bigint, 0) + %s)) "
            "WHERE purpose = 'wc:qa_counters' RETURNING (config->>%s)::bigint",
            [[key], key, count, key])
        top = cur.fetchone()[0]
    return list(range(top - count + 1, top + 1))


def _level(name: str) -> int:
    """The level a record made here starts at, as one made through the door does (access.py): at the
    column's own default, 0, only an admin would see it."""
    from apps.core.services.access import new_record_level
    return new_record_level(name)


def _documents(purpose: str):
    from apps.docs.models import Document
    return Document.objects.filter(purpose=purpose).order_by('pk')


def standard_answers() -> Dict[int, dict]:
    doc = _documents(ANSWERS).first()
    return {a['id']: a for a in ((doc.config or {}).get('answers') or [])} if doc else {}


def on_document_save(ctx) -> None:
    """Give a set's questions, or the standard answers, their ids as the Document is saved."""
    if ctx.obj.purpose not in (TEMPLATE, ANSWERS):
        return
    with connection.cursor() as cur:
        cur.execute('SELECT pg_advisory_xact_lock(%s)', [_LOCK])
    if ctx.obj.purpose == ANSWERS:
        _keep_answers(ctx.obj)
    else:
        _keep_questions(ctx.obj)


def _stored(doc, branch: str) -> Dict[int, dict]:
    config = (type(doc).objects.filter(pk=doc.pk).values_list('config', flat=True).first() or {}) if doc.pk else {}
    return {row['id']: row for row in (config.get(branch) or []) if isinstance(row.get('id'), int)}


def _typed(schema, row, what: str) -> dict:
    from pydantic import ValidationError
    try:
        return schema.model_validate(row).model_dump(exclude_none=True)
    except ValidationError as e:
        said = '; '.join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors())
        _refuse(400, f'{what}_not_understood', f'This {what} cannot be kept as it is written ({said}).', {'row': row})


def _keep_answers(doc) -> None:
    from apps.docs.models.document_pydantic import QaStandardAnswer
    other = _documents(ANSWERS).exclude(pk=doc.pk).first()
    if other:
        _refuse(409, 'one_list_of_answers',
                f'The standard answers are kept in one document, {other.ida or other.pk}. Add the answers there.',
                {'document_id': other.pk})
    had = _stored(doc, 'answers')
    by_uuid = {a.get('uuid'): a for a in had.values()}
    config = dict(doc.config or {})
    kept: Dict[int, dict] = {}
    new = []
    seen = {}
    for row in config.get('answers') or []:
        row = _typed(QaStandardAnswer, {'answer': row} if isinstance(row, str) else row, 'answer')
        was = had.get(row.get('id')) or by_uuid.get(row.get('uuid') or None)
        words = plain(row['answer'])
        if not words:
            _refuse(400, 'answer_has_no_words', 'A standard answer needs its words.')
        if words in seen:
            _refuse(409, 'answer_listed_twice', f"\"{row['answer']}\" is already a standard answer.",
                    {'answer': row['answer']})
        seen[words] = True
        if was:
            row.update(id=was['id'], uuid=was['uuid'],
                       rev=was.get('rev', 1) + (row['answer'] != was['answer']))
            kept[row['id']] = row
        else:
            row['uuid'] = row.get('uuid') or answer_uuid(row['answer'])
            row['rev'] = 1
            new.append(row)
    for row, given in zip(new, allocate_ids('answer', len(new))):
        row['id'] = given
        kept[given] = row
    for missing in set(had) - set(kept):
        kept[missing] = {**had[missing], 'is_active': False}
    config['answers'] = [kept[k] for k in sorted(kept)]
    doc.config = config


def _answers_for(words: List[str]) -> List[int]:
    """The ids of these answers, adding to the one list what it does not have."""
    from apps.docs.models import Document
    doc = _documents(ANSWERS).select_for_update().first()
    if doc is None:
        doc = Document(name='Standard answers', description='The answers every checklist draws on.',
                       body='The one list of answers every checklist draws on. Each keeps its number for good, so an answer is counted over every job.',
                       status='active', purpose=ANSWERS, security_level=_level('document'), config={'answers': []})
    config = dict(doc.config or {})
    rows = list(config.get('answers') or [])
    known = {plain(a['answer']): a for a in rows}
    lacking = list({plain(w): w.strip() for w in words if plain(w) not in known}.values())
    changed = bool(lacking)
    for word, given in zip(lacking, allocate_ids('answer', len(lacking))):
        row = {'id': given, 'uuid': answer_uuid(word), 'rev': 1, 'answer': word, 'is_active': True}
        rows.append(row)
        known[plain(word)] = row
    for word in words:
        if not known[plain(word)].get('is_active', True):
            known[plain(word)]['is_active'] = changed = True      # offered again
    if changed:
        config['answers'] = rows
        doc.config = config
        doc.save()
    return list(dict.fromkeys(known[plain(w)]['id'] for w in words))


def _known_question(uid: Optional[str]) -> Optional[dict]:
    """The question with this uuid in any set: a copied set keeps its question ids."""
    if not uid:
        return None
    doc = _documents(TEMPLATE).filter(config__questions__contains=[{'uuid': uid}]).first()
    return next((q for q in doc.config['questions'] if q.get('uuid') == uid), None) if doc else None


def _keep_questions(doc) -> None:
    from apps.docs.models.document_pydantic import QaQuestion
    had = _stored(doc, 'questions')
    by_uuid = {q.get('uuid'): q for q in had.values()}
    config = dict(doc.config or {})
    listed = standard_answers()
    out, new, used = [], [], set()
    for raw in config.get('questions') or []:
        raw = dict(raw)
        offered = raw.pop('answers', None) or []
        sent_id = raw.get('id')
        if not isinstance(sent_id, int):
            raw.pop('id', None)                                   # a set written by hand ('RCV-1')
        row = _typed(QaQuestion, raw, 'question')
        if not plain(row['question']):
            _refuse(400, 'question_has_no_words', 'A question needs its words.')
        unknown = [i for i in row['answer_ids'] if i not in listed]
        if unknown:
            _refuse(400, 'answer_not_listed',
                    'An answer id that is not in the standard answers cannot be offered. Send its words in "answers".',
                    {'answer_ids': unknown})
        words = [a if isinstance(a, str) else str((a or {}).get('answer') or '') for a in offered]
        if any(not plain(w) for w in words):
            _refuse(400, 'answer_has_no_words', f"An answer offered by \"{row['question']}\" has no words.")
        if words:
            row['answer_ids'] = list(dict.fromkeys(row['answer_ids'] + _answers_for(words)))
        was = had.get(row.get('id')) or by_uuid.get(row.get('uuid') or None) or _known_question(row.get('uuid'))
        if was and was['id'] not in used:
            row.update(id=was['id'], uuid=was['uuid'],
                       rev=was.get('rev', 1) + (row['question'] != was['question']))
            used.add(row['id'])
        else:
            row['uuid'] = (row.get('uuid') if not was else None) or str(uuid_lib.uuid4())
            row['rev'] = 1
            new.append(row)
        out.append(row)
    for row, given in zip(new, allocate_ids('question', len(new))):
        row['id'] = given
        used.add(given)
    out += [{**had[k], 'is_active': False} for k in had if k not in used]
    config['questions'] = out
    doc.config = config


# ── rounds ────────────────────────────────────────────────────────────

def _entries(parent_model: str, parent_id: int):
    from apps.docs.models import QuestionAnswer
    return QuestionAnswer.objects.filter(parent_model=parent_model, parent_id=parent_id)


def is_signed(entry) -> bool:
    """Is this entry's round signed off, or is it the signoff?"""
    if entry.purpose == SIGNOFF:
        return True
    return bool(entry.round) and _entries(entry.parent_model, entry.parent_id).filter(
        purpose=SIGNOFF, document_id=entry.document_id, round=entry.round).exists()


def refuse_if_signed(entry) -> None:
    if is_signed(entry):
        _refuse(409, 'signed_off',
                'This round is signed off, so it stays as it was signed. To correct it, ask the set '
                'again with "corrects" and this round\'s number.',
                {'round': entry.round, 'document_id': entry.document_id})


def _number(value, name: str, needed: bool = False) -> Optional[int]:
    if value in (None, ''):
        if needed:
            _refuse(400, f'{name}_required', f'Name the {name}.')
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        _refuse(400, f'{name}_not_a_number', f'{name} is a number.', {name: str(value)[:80]})


def _visible(actor, model_key: str, pk: int):
    from apps.core.services.door import resolve_model
    from apps.core.services.record_serialize import visible_queryset
    rows = visible_queryset(model_key, actor=actor)[1] if actor.is_guarded else resolve_model(model_key)[0].objects.all()
    return rows.filter(pk=pk).first()


def _answered(entry) -> bool:
    return bool(entry.answer_ids or (entry.answer or '').strip())


def _questions(doc) -> List[dict]:
    """The set's questions, each with its ids; a set stored past the door without them is refused."""
    questions = (doc.config or {}).get('questions') or []
    if any(not isinstance(q.get('id'), int) or not q.get('uuid') for q in questions):
        _refuse(409, 'set_has_no_ids', f'The questions of "{doc.name}" have no ids yet, so their answers could not '
                'be counted. Open the checklist and save it: the save gives them.', {'document_id': doc.pk})
    return questions


def ask_set(ctx) -> Dict[str, Any]:
    """Ask a set on this record. The record is locked by the command, so rounds number in turn."""
    from apps.docs.models import QuestionAnswer
    data, parent = ctx.data or {}, ctx.obj
    document_id = _number(data.get('document_id'), 'document_id', needed=True)
    corrects = _number(data.get('corrects'), 'corrects')
    doc = _visible(ctx.actor, 'document', document_id)
    if doc is None or doc.purpose != TEMPLATE or not doc.is_active:
        _refuse(404, 'no_such_set', 'There is no checklist with that document_id.', {'document_id': document_id})
    asked = [q for q in _questions(doc) if q.get('is_active', True)]
    if not asked:
        _refuse(409, 'set_is_empty', f'"{doc.name}" has no questions to ask.', {'document_id': document_id})

    rows = _entries(ctx.model_key, parent.pk).filter(document_id=doc.pk)
    last = max(rows.values_list('round', flat=True), default=0)
    before: Dict[int, Any] = {}
    if corrects is not None:
        signed = rows.filter(purpose=SIGNOFF, round=corrects).exists()
        if not signed:
            _refuse(409, 'round_not_signed', f'Round {corrects} is not signed off, so it can be changed as it is.',
                    {'round': corrects})
        by = rows.filter(purpose=CHECKLIST, config__checklist__corrects=corrects).first()
        if by:
            _refuse(409, 'already_corrected', f'Round {by.round} already corrects round {corrects}.', {'round': by.round})
        before = {e.question_id: e for e in rows.filter(purpose=CHECKLIST, round=corrects)}
    elif last:
        latest = list(rows.filter(purpose=CHECKLIST, round=last))
        if latest and not any(map(_answered, latest)) and not is_signed(latest[0]):
            return {'round': last, 'asked': len(latest), 'made': False,
                    'process_note': f'{doc.name}: round {last} is already waiting for answers'}

    listed = standard_answers()
    for n, q in enumerate(asked, 1):
        entry = QuestionAnswer(
            purpose=CHECKLIST, status='open', question=q['question'], question_id=q['id'],
            document_id=doc.pk, round=last + 1, sequence=n,
            parent_model=ctx.model_key, parent_id=parent.pk, security_level=_level('question_answer'),
            config={'checklist': {
                'set': doc.name or '', 'uuid': q['uuid'], 'rev': q.get('rev', 1), 'corrects': corrects,
                'category': q.get('category') or '', 'typed': '',
                'answers': [{k: listed[i][k] for k in ('id', 'uuid', 'rev', 'answer')}
                            for i in q.get('answer_ids') or [] if i in listed]}})
        old = before.get(q['id'])
        if old is not None and _answered(old):         # a correction starts from what was signed
            entry.answer, entry.answer_ids, entry.status = old.answer, old.answer_ids, old.status
            entry.answered_by, entry.dt_completed = old.answered_by, old.dt_completed
            entry.config['checklist']['typed'] = (old.config.get('checklist') or {}).get('typed', '')
        entry.save()
    return {'round': last + 1, 'asked': len(asked), 'made': True,
            'process_note': f'{doc.name}: round {last + 1} asked, {len(asked)} questions'
                            + (f', correcting round {corrects}' if corrects else '')}


def answer_entry(entry, user, data: dict) -> None:
    """Answer one checklist entry: standard answers by id, typed words, or both. It may be
    answered again until its round is signed."""
    from .question_commands import stamp
    refuse_if_signed(entry)
    kept = (entry.config or {}).get('checklist') or {}
    offered = {a['id']: a for a in kept.get('answers') or []}
    sent = data.get('answer_ids') or []
    if not isinstance(sent, list) or any(isinstance(i, bool) or not isinstance(i, int) for i in sent):
        _refuse(400, 'answer_ids_not_numbers', 'answer_ids is a list of the ids of the answers picked.')
    picked = list(dict.fromkeys(sent))
    unknown = [i for i in picked if i not in offered]
    if unknown:
        _refuse(400, 'answer_not_offered',
                'That answer is not one of this question\'s. Send other words as "text".',
                {'answer_ids': unknown, 'offered': sorted(offered)})
    typed = str(data.get('text') or '').strip()
    match = next((i for i, a in offered.items() if plain(a['answer']) == plain(typed)), None) if typed else None
    if match is not None:                              # typed in the words of a standard answer: it is that answer
        picked, typed = list(dict.fromkeys(picked + [match])), ''
    if not picked and not typed:
        _refuse(400, 'text_required', 'Give the answer: "answer_ids", "text", or both.')
    entry.answer_ids = picked
    entry.answer = '; '.join([offered[i]['answer'] for i in picked] + ([typed] if typed else []))
    if entry.round:
        entry.config = {**entry.config, 'checklist': {**kept, 'typed': typed}}
    entry.answered_by = stamp(user)
    entry.dt_completed = entry.answered_by['dt']
    entry.status = 'complete'
    entry.save()


# ── signoff ───────────────────────────────────────────────────────────

def as_signed(entries) -> List[dict]:
    return [{'id': e.pk, 'question_id': e.question_id, 'rev': ((e.config or {}).get('checklist') or {}).get('rev'),
             'question': e.question or '', 'answer_ids': list(e.answer_ids or []), 'answer': e.answer or '',
             'answered_by': e.answered_by, 'dt_completed': e.dt_completed or 0} for e in entries]


def fingerprint(signed: List[dict]) -> str:
    return hashlib.sha256(json.dumps(signed, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
                          .encode()).hexdigest()


def sign_off(ctx) -> Dict[str, Any]:
    """Sign a round of a set, or, with no set, the record itself. Open questions are counted and
    listed in what is signed; they do not stop it. An Action with nothing left unsigned is complete."""
    from apps.core.services.comment_stamp import append_comment
    from apps.docs.models import QuestionAnswer
    from .question_commands import _name, stamp
    from .share_links import is_agent
    data, parent = ctx.data or {}, ctx.obj
    user = getattr(ctx.actor, 'user', None)
    if user is None or not getattr(user, 'pk', None):
        _refuse(403, 'person_required', 'A person with a login signs off.')
    by_agent = is_agent(user)
    if by_agent and not agents_may_sign_off():
        _refuse(403, 'person_signs', 'A person signs off here. An agent asks, answers and comments; ask the '
                'person responsible to sign, or ask an admin to let agents sign.')
    document_id = _number(data.get('document_id'), 'document_id')
    number = _number(data.get('round'), 'round')
    note = str(data.get('note') or '').strip()
    for_id = _number(data.get('for_id'), 'for_id')
    for_name = str(data.get('for_name') or '').strip()
    if for_id is not None:
        person = _visible(ctx.actor, 'contact', for_id)
        if person is None:
            _refuse(404, 'no_such_contact', 'There is no contact with that for_id.', {'for_id': for_id})
        for_name = for_name or _name(person)

    rows = _entries(ctx.model_key, parent.pk)
    if document_id is None:
        if number is not None:
            _refuse(400, 'document_id_required', 'A round is of a set: name its document_id.')
        title = 'this record'
        number = rows.filter(purpose=SIGNOFF, document_id__isnull=True).count() + 1
        entries = list(rows.select_for_update().filter(purpose=CHECKLIST, round=0).order_by('sequence', 'pk'))
    else:
        asked = rows.filter(purpose=CHECKLIST, document_id=document_id)
        number = number or max(asked.values_list('round', flat=True), default=0)
        entries = list(asked.select_for_update().filter(round=number).order_by('sequence', 'pk'))
        if not entries:
            _refuse(404, 'no_such_round', 'That set has not been asked on this record.',
                    {'document_id': document_id, 'round': number})
        if is_signed(entries[0]):
            _refuse(409, 'signed_off', f'Round {number} is already signed off.', {'round': number})
        title = (entries[0].config.get('checklist') or {}).get('set') or 'checklist'

    signed = as_signed(entries)
    answered = sum(map(_answered, entries))
    who = stamp(user)
    said = f'Signed off {title}' + (f' round {number}' if document_id else '')
    if entries:
        said += f', {answered} of {len(entries)} answered'
    said += f', by an agent login, {_name(user)} ({user.email})' if by_agent else ''
    said += (f', for {for_name}' if for_name else '') + (f': {note}' if note else '')
    # The signoff holds a copy of every entry, so it is as hidden as the most hidden of them (0 is admins only).
    levels = [e.security_level for e in entries] or [_level('question_answer')]
    row = QuestionAnswer(
        security_level=0 if 0 in levels else max(levels), purpose=SIGNOFF, status='complete', question=f'Signoff: {title}', answer=said,
        document_id=document_id, round=number, parent_model=ctx.model_key, parent_id=parent.pk,
        answered_by=who, dt_completed=who['dt'],
        config={'signoff': {'by': _name(user), 'by_agent': by_agent, 'for_name': for_name, 'for_id': for_id, 'note': note,
                            'answered': answered, 'open': len(entries) - answered,
                            'entries': signed, 'sha256': fingerprint(signed)}})
    append_comment(row, 'process', said, user=user, source=f'{ctx.model_key}~sign_off')
    row.save()

    complete = ctx.model_key == 'action' and not _unsigned(parent)
    if complete:
        from apps.core.services.action_complete import completion
        from apps.core.services.save import save_record
        if parent.status != 'complete':
            save_record(ctx.actor, {'id': parent.pk, 'version': parent.version}, model_key='action',
                        server_set=completion())
            parent.refresh_from_db()
    return {'signoff_id': row.pk, 'round': number, 'answered': answered, 'open': len(entries) - answered,
            'action_complete': complete, 'process_note': said}


def _sets_the_switch(actor) -> bool:
    """The owner (a superuser) or an admin, by their own login. An agent never lets agents sign."""
    from apps.core.services.access import is_admin
    from .share_links import is_agent
    return is_admin(actor) and not is_agent(actor.user)


def agent_sign_off(ctx) -> Dict[str, Any]:
    """Whether an agent login may sign off: {on: true or false}, kept in the company profile."""
    if not _sets_the_switch(ctx.actor):
        _refuse(403, 'admin_required', 'The owner or an admin says whether agents may sign off.')
    company, on = ctx.obj, (ctx.data or {}).get('on')
    if company.purpose != 'wc:company_profile':
        _refuse(400, 'not_the_company_profile', 'Whether agents may sign off is kept in the company profile Setting.')
    if not isinstance(on, bool):
        _refuse(400, 'on_required', 'on is true or false.')
    # Its own value and no other: a stale value elsewhere in the profile does not stop the switch.
    # The command holds the row's lock.
    from django.db.models import F
    from .question_commands import _now_ms
    type(company).objects.filter(pk=company.pk).update(
        config={**(company.config or {}), 'sign_off': {'agents': on}}, version=F('version') + 1, dt_modified=_now_ms())
    return {'agents': on, 'process_note': f"Sign-off by agent logins turned {'on' if on else 'off'}"}


def _unsigned(parent) -> bool:
    """Has this action a set whose latest round is not signed?"""
    rows = _entries('action', parent.pk)
    latest: Dict[int, int] = {}
    for doc, number in rows.filter(purpose=CHECKLIST, round__gt=0).values_list('document_id', 'round'):
        latest[doc] = max(number, latest.get(doc, 0))
    signed = set(rows.filter(purpose=SIGNOFF).values_list('document_id', 'round'))
    return any(pair not in signed for pair in latest.items())


# ── the tally ─────────────────────────────────────────────────────────

def tally(ctx) -> Dict[str, Any]:
    """How each of a set's questions was answered, on every record the caller can see and in every
    set that asks it. Worked out from the entries each time; nothing is stored. A corrected round gives way to its correction unless
    ``rounds`` is 'all'; repeats always count."""
    from datetime import datetime, timezone
    from apps.core.services.record_serialize import visible_queryset
    from apps.core.services.role_filter import get_allowed_fields
    from apps.docs.models import QuestionAnswer
    from django.db.models import Q
    data, actor, doc = ctx.data or {}, ctx.actor, ctx.obj
    if doc.purpose != TEMPLATE:
        _refuse(400, 'not_a_checklist', 'A tally is of a checklist, and that document is not one.')
    by = str(data.get('by') or '')
    if by and by not in TALLY_BY:
        _refuse(400, 'by_not_listed', 'A tally is split by ' + ', '.join(TALLY_BY) + '.', {'by': list(TALLY_BY)})
    which = str(data.get('rounds') or 'counted')
    if which not in ('counted', 'all'):
        _refuse(400, 'rounds_not_listed', 'rounds is counted or all.', {'rounds': ['counted', 'all']})
    rows = QuestionAnswer.objects.all()
    if actor.is_guarded:
        may = get_allowed_fields(actor, 'question_answer', mode='view')
        shown = {'question', 'answer', 'answer_ids'} | ({TALLY_BY[by]} if by else set())
        tops = {str(f).split('.')[0] for f in may or ()}
        if '*' not in tops and not shown <= tops:
            _refuse(403, 'command_not_permitted', 'Your role does not read what this tally shows: '
                    + ', '.join(sorted(shown - tops)) + '.')
        rows = visible_queryset('question_answer', actor=actor)[1]
    asks = [q['id'] for q in _questions(doc)]
    rows = rows.filter(purpose=CHECKLIST, question_id__isnull=False, round__gt=0).filter(
        Q(question_id__in=asks) | Q(document_id=doc.pk))       # and what it asked before an edit
    for name in ('question_id', 'parent_id'):
        value = _number(data.get(name), name)
        if value is not None:
            rows = rows.filter(**{name: value})
    if data.get('parent_model'):
        rows = rows.filter(parent_model=str(data['parent_model']))

    read = list(rows.order_by('question_id', 'pk').values(
        'question_id', 'question', 'answer_ids', 'document_id', 'round', 'parent_model', 'parent_id',
        'answered_by', 'dt_completed', 'config__checklist'))
    place = lambda r: (r['parent_model'], r['parent_id'], r['document_id'])  # noqa: E731
    replaced = {(*place(r), r['config__checklist'].get('corrects')) for r in read
                if r['config__checklist'].get('corrects')} if which == 'counted' else set()
    signed = set(QuestionAnswer.objects.filter(purpose=SIGNOFF, document_id__isnull=False)
                 .values_list('parent_model', 'parent_id', 'document_id', 'round'))

    def split(r) -> str:
        if by == 'parent':
            return f"{r['parent_model']} {r['parent_id']}"
        if by == 'person':
            return str((r['answered_by'] or {}).get('email') or '')
        if by == 'month':
            return (datetime.fromtimestamp(r['dt_completed'] / 1000, timezone.utc).strftime('%Y-%m')
                    if r['dt_completed'] else '')
        return str(r['document_id' if by == 'document' else 'round']) if by else ''

    words = {i: a['answer'] for i, a in standard_answers().items()}
    found: Dict[tuple, dict] = {}
    for r in read:
        if (*place(r), r['round']) in replaced:
            continue
        kept = r['config__checklist']
        one = found.setdefault((r['question_id'], split(r)), {
            'asked': 0, 'open': 0, 'typed': Counter(), 'signed': 0, 'picked': Counter()})
        one['question'] = r['question']                # the latest words it was asked in
        one['asked'] += 1
        one['signed'] += (*place(r), r['round']) in signed
        one['picked'].update(r['answer_ids'] or [])
        if kept.get('typed'):
            one['typed'][' '.join(kept['typed'].split())] += 1
        if not r['answer_ids'] and not kept.get('typed'):
            one['open'] += 1
    return {'questions': [
        {'question_id': q, 'question': one['question'], **({by: part} if by else {}),
         'asked': one['asked'], 'open': one['open'], 'signed': one['signed'],
         'answers': [{'id': i, 'answer': words.get(i, ''), 'count': n} for i, n in one['picked'].most_common()],
         'typed': [{'answer': w, 'count': n} for w, n in one['typed'].most_common()]}
        for (q, part), one in sorted(found.items())]}


def register() -> None:
    from apps.core.services.verbs import register_command
    for model_key in PARENTS:
        register_command(model_key, COMMANDS[0], ask_set, says=('round', 'asked', 'made'), makes=('question_answer',))
        register_command(model_key, COMMANDS[1], sign_off, makes=('question_answer',),
                         says=('signoff_id', 'round', 'answered', 'open', 'action_complete'))
    register_command('setting', 'agent_sign_off', agent_sign_off, admit=_sets_the_switch, says=('agents',))
    register_command('document', 'tally', tally, tells=('questions',))
