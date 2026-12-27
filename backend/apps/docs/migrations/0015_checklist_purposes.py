import importlib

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


class Migration(migrations.Migration):

    dependencies = [('docs', '0014_checklist_rounds'), ('core', '0112_rep_reads_named_settings')]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
