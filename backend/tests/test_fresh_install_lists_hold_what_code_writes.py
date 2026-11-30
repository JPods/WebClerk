"""On a database built the way a new one is, every value the code writes for a select-listed field
is on its list (the lead, 2026-11-29).

The values are read from the code itself (ast): string literals given to a select-listed field in
Model.objects.create / get_or_create / update_or_create, in a Model(...) constructor, and in
save_record({...} or dict(...), model_key='x'). Assignments such as obj.status = 'x' are not seen.
"""
import ast
from pathlib import Path

import pytest
from django.core.management import call_command

pytestmark = pytest.mark.django_db
APPS = Path(__file__).resolve().parents[1] / 'apps'
CREATORS = {'create', 'get_or_create', 'update_or_create'}


def _model_keys():
    from django.apps import apps as dj
    return {m.__name__: m._meta.model_name for m in dj.get_models()}


def _literals(node):
    out = {}
    if isinstance(node, ast.Dict):
        for k, v in zip(node.keys, node.values):
            if isinstance(k, ast.Constant) and isinstance(v, ast.Constant) and isinstance(v.value, str):
                out[k.value] = v.value
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'dict':
        out.update({kw.arg: kw.value.value for kw in node.keywords
                    if kw.arg and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str)})
    return out


def written():
    """{(model_key, field, value): 'file:line'} for every literal write the scan sees."""
    names = _model_keys()
    found = {}
    for path in APPS.rglob('*.py'):
        if 'migrations' in path.parts or 'tests' in path.parts:
            continue
        try:
            tree = ast.parse(path.read_text())
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            model, pairs = None, {}
            f = node.func
            if isinstance(f, ast.Attribute) and f.attr in CREATORS and isinstance(f.value, ast.Attribute) \
                    and f.value.attr == 'objects' and isinstance(f.value.value, ast.Name):
                model = names.get(f.value.value.id)
            elif isinstance(f, ast.Name) and f.id in names:
                model = names[f.id]
            elif isinstance(f, ast.Name) and f.id == 'save_record':
                key = next((kw.value.value for kw in node.keywords if kw.arg == 'model_key'
                            and isinstance(kw.value, ast.Constant)), None)
                model = key
                for arg in node.args:
                    pairs.update(_literals(arg))
            if not model:
                continue
            for kw in node.keywords:
                if kw.arg and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                    pairs[kw.arg] = kw.value.value
                if kw.arg == 'defaults':
                    pairs.update(_literals(kw.value))
            for field, value in pairs.items():
                if value:
                    found.setdefault((model, field, value), f'{path.relative_to(APPS.parent)}:{node.lineno}')
    return found


#: Known and ruled, waiting on a file the lead holds: (model, field, value) -> why.
HELD = {
    ('workorderline', 'status', 'planned'): 'production_fulfill.spawn_workorder writes it; ruled: the '
    'writer drops it. production_fulfill.py is held by the lead (2026-11-29, order~complete with Bill).',
}


def off_the_lists():
    from apps.core.services import select_lists
    misses = []
    for (model, field, value), where in sorted(written().items()):
        try:
            listed = select_lists.lists(model)
        except Exception:
            continue
        if (model, field, value) in HELD:
            continue
        if field in listed and value not in listed[field]:
            misses.append(f'{model}.{field} = {value!r}  ({where})')
    return misses


def test_every_value_the_code_writes_is_on_its_list_on_a_fresh_install():
    call_command('seed_freshstart', verbosity=0)
    call_command('unpack_init_bundle', verbosity=0)
    misses = off_the_lists()
    assert not misses, '\n' + '\n'.join(misses)


def test_collapse_moves_second_words_through_the_door_report_first(capsys):
    from apps.core.models.action import Action
    from apps.core.models.log import Log
    a = Action.objects.create(status='planned', kanban_column='todo', action={'en': 'x'})
    call_command('collapse_listed_values')
    a.refresh_from_db()
    assert a.status == 'planned' and 'action.status' in capsys.readouterr().out
    call_command('collapse_listed_values', '--apply')
    a.refresh_from_db()
    assert (a.status, a.kanban_column) == ('open', 'Backlog')
    assert Log.objects.filter(purpose='audit', model_name__iexact='action', record_id=a.pk).exists()


@pytest.mark.xfail(strict=True, reason="Waiting for a ruling (the lead, 2026-11-30): the bundles list 'draft' first on "
                   "every document, and no lifecycle (validate_status.TRANSITIONS) has it. Drop 'draft' from the "
                   "document lists or add it to TRANSITIONS; then remove this mark.")
def test_every_listed_document_status_has_a_lifecycle_entry():
    import json
    from apps.transactions.services.validate_status import TERMINAL, TRANSITIONS
    bundle = json.loads((APPS.parent / 'init-bundle.json').read_text())
    for s in bundle['settings']:
        model = s.get('parent_model')
        if s.get('purpose') != 'wc:model' or model not in TRANSITIONS:
            continue
        listed = {o['value'] for o in (s['config'].get('selectlists') or {}).get('status') or []}
        known = set(TRANSITIONS[model]) | {t for ts in TRANSITIONS[model].values() for t in ts} | TERMINAL | {'delete'}
        assert 'draft' not in listed or 'draft' in known, model
