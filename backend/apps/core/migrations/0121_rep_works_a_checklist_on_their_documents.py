"""A rep answers and signs off a checklist on a quote or order they are the rep on (Q744, Bill 2026-12-27).

The definitions of question_answer and document are given the rep block that ships: a checklist's entries and
signoffs on quotes and orders, and the checklists there are to ask. The older shipped files gave a rep a view
list with no scope and nothing to edit, which reads no row; that one is replaced too. Any other rep block is the
company's own: it is left alone and printed. Frozen: the blocks are literals here. Safe to run again.
"""
from django.db import migrations

QUESTIONS = {'purpose__in': ['checklist', 'signoff'], 'parent_model__in': ['quote', 'order']}
SETS = {'purpose': 'checklist'}
BLOCKS = {
    'question_answer': {
        'view': ['id', 'ida', 'uuid', 'version', 'is_active', 'dt_created', 'dt_modified', 'dt_completed', 'purpose',
                 'status', 'question', 'answer', 'answer_ids', 'answered_by.dt', 'answered_by.email',
                 'answered_by.id', 'document_id', 'question_id', 'round', 'sequence', 'parent_model', 'parent_id',
                 'config.checklist.answers.answer', 'config.checklist.answers.id', 'config.checklist.answers.rev',
                 'config.checklist.answers.uuid', 'config.checklist.category', 'config.checklist.corrects',
                 'config.checklist.rev', 'config.checklist.set', 'config.checklist.typed', 'config.checklist.uuid',
                 'config.signoff.answered', 'config.signoff.by', 'config.signoff.by_agent',
                 'config.signoff.entries.answer', 'config.signoff.entries.answer_ids',
                 'config.signoff.entries.answered_by', 'config.signoff.entries.dt_completed',
                 'config.signoff.entries.id', 'config.signoff.entries.question', 'config.signoff.entries.question_id',
                 'config.signoff.entries.rev', 'config.signoff.for_id', 'config.signoff.for_name',
                 'config.signoff.note', 'config.signoff.open', 'config.signoff.sha256'],
        'edit': ['answer', 'answer_ids'], 'scope': QUESTIONS, 'edit_scope': {}, 'create': True, 'delete': False},
    'document': {
        'view': ['id', 'ida', 'uuid', 'version', 'is_active', 'dt_created', 'dt_modified', 'purpose', 'status',
                 'name', 'description'],
        'edit': [], 'scope': SETS, 'edit_scope': {}, 'create': False, 'delete': False},
}


def with_the_block(key, config):
    """A definition's config with the rep's block; unchanged when it has no roles, or a rep block of the company's."""
    access = config.get('access')
    roles = access.get('roles') if isinstance(access, dict) else None
    if not isinstance(roles, dict):
        return config
    held = roles.get('rep')
    if held is not None:
        # The older shipped one, or the same with the scope access.as_ruled has since given it.
        shipped = (isinstance(held, dict) and not held.get('edit') and not held.get('create')
                   and held.get('scope', BLOCKS[key]['scope']) == BLOCKS[key]['scope'])
        if not shipped:
            return config
    return {**config, 'access': {**access, 'roles': {**roles, 'rep': BLOCKS[key]}}}


def forward(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for s in Setting.objects.filter(purpose='wc:model', parent_model__gt='').order_by('parent_model', 'pk'):
        key = s.parent_model.lower()
        if key not in BLOCKS or not isinstance(s.config, dict):
            continue
        config = with_the_block(key, s.config)
        if config != s.config:
            print(f'  core.0121 {key}: a rep works a checklist on their quotes and orders')
            Setting.objects.filter(pk=s.pk).update(config=config)
        elif ((s.config.get('access') or {}).get('roles') or {}).get('rep') not in (None, BLOCKS[key]):
            print(f"  core.0121 {key}: the company's own rep block is left alone (Setting {s.pk})")
    from apps.core.services.access import clear_cache
    clear_cache()


class Migration(migrations.Migration):
    dependencies = [('core', '0120_rep_edits_quotes_and_orders_as_sales_does')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
