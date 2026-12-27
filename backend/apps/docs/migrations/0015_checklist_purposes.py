import importlib
import time
import uuid

from django.db import migrations

# A checklist, and the one list of standard answers, are known by the Document's purpose: a save
# writes refs.keywords anew, which lost the keyword 'qa_template' that marked a checklist.
PURPOSES = {
    'document': [{'label': 'Checklist', 'value': 'checklist'}, {'label': 'Standard answers', 'value': 'standard-answers'}],
    'question_answer': [{'label': 'Signoff', 'value': 'signoff'}],
}

# The same uuid as init-bundle.json's.
SIGNOFF = {'uuid': '5e0c9b1e-7a64-4d0f-8c1b-2f6d3a94e7c5', 'name': 'Checklist Signoff', 'target_model': 'question_answer',
           'description': 'What was signed off: each question, its answer, who answered, who signed and for whom',
           'purpose': 'seed', 'output_type': 'print', 'category': 'report', 'sort_order': 3, 'is_active': True,
           'config': {'template': 'checklist_signoff'}}

# A leaf added later is in no stored access list until someone adds it: with none of these the
# qa panel got rows with no round, no offered answers and no signoff, for an admin too.
NEW_LEAVES = {
    'question_answer': [
        'answer_ids', 'dt_completed', 'round', 'config.checklist.answers.answer',
        'config.checklist.answers.id', 'config.checklist.answers.rev',
        'config.checklist.answers.uuid', 'config.checklist.category', 'config.checklist.corrects',
        'config.checklist.rev', 'config.checklist.set', 'config.checklist.typed',
        'config.checklist.uuid', 'config.signoff.answered', 'config.signoff.by',
        'config.signoff.by_agent',
        'config.signoff.entries.answer', 'config.signoff.entries.answer_ids',
        'config.signoff.entries.answered_by', 'config.signoff.entries.dt_completed',
        'config.signoff.entries.id', 'config.signoff.entries.question',
        'config.signoff.entries.question_id', 'config.signoff.entries.rev', 'config.signoff.for_id',
        'config.signoff.for_name', 'config.signoff.note', 'config.signoff.open',
        'config.signoff.sha256'],
    'document': [
        'config.pass_threshold', 'config.answers.answer', 'config.answers.id',
        'config.answers.is_active', 'config.answers.rev', 'config.answers.uuid'],
}
#: The columns 0014 took away or renamed.
GONE = ('answer_id', 'document')

RENAMED = {'document': 'document_id', 'answer_id': 'answer_ids'}
#: What field_behaviors.py gives the new name; it gives answer_ids none.
DOCUMENT_ID = {'type': 'lookup', 'model': 'document', 'label': 'document id'}


def renamed(config):
    """The question_answer definition with 0014's column names in its forms, field lists and
    behaviors. A lookup's own ``model: document`` names the model and stays."""
    def form(node):
        if isinstance(node, dict):
            node = {k: form(v) for k, v in node.items()}
            was = node.get('field')
            if isinstance(was, str) and was in RENAMED:
                node['field'] = RENAMED[was]
                if node.get('label') == was:
                    node['label'] = RENAMED[was]
            return node
        if isinstance(node, list):
            return [RENAMED.get(v, v) if isinstance(v, str) else form(v) for v in node]
        return node
    config = {**config, **{k: form(config[k]) for k in ('layout', 'field_groups') if k in config}}
    behaviors = config.get('behaviors')
    if isinstance(behaviors, dict) and behaviors:
        config['behaviors'] = {**{k: v for k, v in behaviors.items() if k not in RENAMED},
                               'document_id': DOCUMENT_ID, 'round': {'type': 'number', 'label': 'round'}}
    return config


def _access(Setting):
    grown = importlib.import_module('apps.core.migrations.0107_cost_log_access_leaves').grown
    for model, leaves in NEW_LEAVES.items():
        for s in Setting.objects.filter(purpose='wc:model', parent_model__iexact=model):
            config = s.config
            if not isinstance(config, dict):
                continue
            for leaf in leaves:
                config = grown(config, leaf)
            sets = (config.get('access') or {}).get('sets')
            if model == 'question_answer' and isinstance(sets, dict):
                config = {**config, 'access': {**config['access'], 'sets': {
                    name: [m for m in members if m not in GONE] if isinstance(members, list) else members
                    for name, members in sets.items()}}}
            if model == 'question_answer':
                config = renamed(config)
            if config != s.config:
                Setting.objects.filter(pk=s.pk).update(config=config)
    from apps.core.services.access import clear_cache
    clear_cache()


#: What a question may hold (document_pydantic.QaQuestion), and the kind of each value.
QUESTION = {'id': int, 'uuid': str, 'rev': int, 'question': str, 'answer_ids': list, 'is_active': bool,
            'category': str, 'type': str, 'sequence': int, 'allow_freeform': bool, 'allow_multiple': bool,
            'require_image': bool, 'image_max': int, 'image_types': list}
#: The sets seed_qa_templates ships: their questions' uuids are made from the ids they were written with,
#: the same in every company, so the shipped words can later be written over them.
SHIPPED = ('qa-receiving', 'qa-shipping', 'qa-customer-onboarding', 'qa-vendor-qualification', 'qa-inventory-count',
           'qa-ncr', 'qa-employee-onboarding')


def _plain(words):
    return ' '.join(str(words or '').split()).casefold()


def _made(kind, name):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f'webclerk:{kind}:{name}'))


def _is(value, kind):
    return isinstance(value, kind) and not (kind is int and isinstance(value, bool))


class _Ids:
    """The next question and answer ids, past every one in use: the counters (checklists.allocate_ids),
    and the ids that old sets and old entries already carry."""

    def __init__(self, apps, sets):
        QuestionAnswer = apps.get_model('docs', 'QuestionAnswer')
        self.Setting = apps.get_model('core', 'Setting')
        self.row = self.Setting.objects.filter(purpose='wc:qa_counters').order_by('pk').first()
        config = (self.row.config if self.row else None) or {}
        questions = [q for doc in sets for q in (doc.config or {}).get('questions') or [] if isinstance(q, dict)]
        answers = [a.get('id') for q in questions for a in q.get('answers') or [] if isinstance(a, dict)]
        rows = QuestionAnswer.objects
        self.top = {
            'question': max([config.get('question_max') or 0, *(q['id'] for q in questions if _is(q.get('id'), int)),
                             *rows.filter(question_id__isnull=False).order_by('-question_id')
                             .values_list('question_id', flat=True)[:1]]),
            'answer': max([config.get('answer_max') or 0, *(a for a in answers if _is(a, int)),
                           *(i for ids in rows.exclude(answer_ids=[]).values_list('answer_ids', flat=True) for i in ids)])}

    def next(self, kind):
        self.top[kind] += 1
        return self.top[kind]

    def keep(self):
        counted = {'question_max': self.top['question'], 'answer_max': self.top['answer']}
        if self.row is None:
            now = int(time.time() * 1000)
            self.Setting(purpose='wc:qa_counters', name='counters', parent_model='question_answer', role='all',
                         is_active=True, uuid=uuid.uuid4(), dt_created=now, dt_modified=now,
                         config=counted).save_base(raw=True, force_insert=True)
        else:
            self.Setting.objects.filter(pk=self.row.pk).update(config={**(self.row.config or {}), **counted})


def _upgrade_sets(apps):
    """Give the questions of a set an earlier version made what a save gives them now: an id, a uuid, and
    their answers as ids of the one list of standard answers. A key a question no longer has is dropped
    and printed; photo_required is now require_image. A set that is already so is left as it is."""
    Document = apps.get_model('docs', 'Document')
    sets = list(Document.objects.filter(purpose='checklist').order_by('pk'))
    ids = _Ids(apps, sets)
    listing = Document.objects.filter(purpose='standard-answers').order_by('pk').first()
    answers = list(((listing.config if listing else None) or {}).get('answers') or [])
    had = len(answers)
    by_words = {_plain(a['answer']): a['id'] for a in answers}
    owner = {}                                      # question id: its uuid, as the sets already upgraded have it
    for doc in sets:
        for q in (doc.config or {}).get('questions') or []:
            if isinstance(q, dict) and _is(q.get('id'), int) and q.get('uuid'):
                owner[q['id']] = q['uuid']

    def answer_id(words):
        if _plain(words) not in by_words:
            given = ids.next('answer')
            answers.append({'id': given, 'uuid': _made('answer', _plain(words)), 'rev': 1, 'answer': words.strip(),
                            'is_active': True})
            by_words[_plain(words)] = given
        return by_words[_plain(words)]

    for doc in sets:
        config = doc.config if isinstance(doc.config, dict) else {}
        out = []
        for n, was in enumerate(config.get('questions') or [], 1):
            def drop(what):
                print(f'  checklist {doc.ida or doc.pk}, question {n}: {what}')
            q = {'question': was} if isinstance(was, str) else dict(was) if isinstance(was, dict) else {}
            if not _plain(q.get('question')):
                drop(f'dropped, it has no words: {was!r}'[:300])
                continue
            photo = q.pop('photo_required', None)
            if photo is not None and q.get('require_image') is None:
                q['require_image'] = bool(photo)
            offered = q.pop('answers', None) or []
            wrote = q.get('id')
            row = {k: v for k, v in q.items() if k in QUESTION and _is(v, QUESTION[k])}
            for k in q:
                if k not in row and q[k] is not None and k != 'id':
                    drop(f'{k} dropped: {q[k]!r}'[:300])
            picked = [i for i in row.get('answer_ids') or [] if _is(i, int)]
            for a in offered if isinstance(offered, list) else []:
                words = a if isinstance(a, str) else a.get('answer') if isinstance(a, dict) else None
                if isinstance(words, str) and _plain(words):
                    picked.append(answer_id(words))
                else:
                    drop(f'an answer dropped, it has no words: {a!r}'[:300])
            row['answer_ids'] = list(dict.fromkeys(picked))
            if not row.get('uuid'):
                shipped = isinstance(wrote, str) and wrote and doc.ida in SHIPPED
                row['uuid'] = _made('question', wrote) if shipped else str(uuid.uuid4())
            if 'id' not in row or owner.get(row['id'], row['uuid']) != row['uuid']:
                row['id'] = ids.next('question')    # none, words, or another question's
            owner[row['id']] = row['uuid']
            out.append({'rev': 1, 'is_active': True, 'category': '', 'type': 'select', **row})
        if out != (config.get('questions') or []):
            Document.objects.filter(pk=doc.pk).update(config={**config, 'questions': out})
    if len(answers) != had:
        if listing:
            Document.objects.filter(pk=listing.pk).update(config={**(listing.config or {}), 'answers': answers})
        else:
            from apps.core.services.access import new_record_level
            now = int(time.time() * 1000)
            Document(name='Standard answers', description='The answers every checklist draws on.', status='active',
                     body='The one list of answers every checklist draws on. Each keeps its number for good, so an answer is counted over every job.',
                     purpose='standard-answers', ida='standard-answers', uuid=uuid.uuid4(), dt_created=now,
                     dt_modified=now, security_level=new_record_level('document'),
                     config={'answers': answers}).save_base(raw=True, force_insert=True)
    if sets:
        ids.keep()


def forward(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    _access(Setting)
    for setting in Setting.objects.filter(purpose='wc:model', parent_model__in=PURPOSES):
        config = dict(setting.config or {})
        lists = dict(config.get('selectlists') or {})
        have = list(lists.get('purpose') or [])
        add = [o for o in PURPOSES[setting.parent_model] if o['value'] not in {h.get('value') for h in have if isinstance(h, dict)}]
        if have and add:                      # with no list, any purpose is taken
            config['selectlists'] = {**lists, 'purpose': have + add}
            Setting.objects.filter(pk=setting.pk).update(config=config)
    Report = apps.get_model('core', 'Report')
    # A company that has reports gets this one; a new company's come with its bundle.
    if Report.objects.exists() and not Report.objects.filter(
            target_model=SIGNOFF['target_model'], name=SIGNOFF['name']).exists():
        Report.objects.create(**SIGNOFF)
    Document = apps.get_model('docs', 'Document')
    # Training quizzes (seed_qa_from_readmes) carried the same keyword and are not checklists.
    # They are named by id: an exclude on refs.tags would leave out every set that has no tags.
    quizzes = Document.objects.filter(refs__tags__contains=['quiz']).values('pk')
    marked = Document.objects.filter(refs__keywords__contains=['qa_template']).exclude(pk__in=quizzes)
    (marked.filter(purpose__isnull=True) | marked.filter(purpose='')).update(purpose='checklist')
    _upgrade_sets(apps)


class Migration(migrations.Migration):

    dependencies = [('docs', '0014_checklist_rounds'), ('core', '0112_rep_reads_named_settings')]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
