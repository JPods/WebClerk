"""Watches what every command writes, in every test that runs one.

A command's registration says which other models it changes (``writes``: on the caller's word,
so the door checks the caller's edit right first) and which its own bookkeeping writes
(``posts``), and what rows its refusals list (``refused``). This holds each command to that: while a command's base runs, a row saved, updated
or deleted in a model it did not declare fails the test that ran it. Loaded for the whole suite
by the root conftest; ``tests/test_command_declarations.py`` walks the registry itself.
"""
import contextvars
import functools

import pytest

#: Written by the door for any save a command makes: the log, the audit row, the pending.
DOOR_KEEPS = ('log', 'pending', 'audit')

_running = contextvars.ContextVar('command_running', default=None)
_found: list = []
_allowed: dict = {}
_wrapped: set = set()


def _labels(name: str) -> set:
    """The tables a declared model is kept in: its own and its parents' (a customer is an org)."""
    if '.' in name:
        return {name}
    from apps.core.services.door import resolve_model
    model = resolve_model(name)[0]._meta.concrete_model
    return {model._meta.label_lower} | {p._meta.label_lower for p in model._meta.get_parent_list()}


def may_write(model_key: str, spec: dict) -> set:
    """Every table a command may write: its own record and that record's lines or document,
    what it declares, and what the door keeps."""
    from apps.core.constants.model_registry import MODEL_REGISTRY
    own = [model_key]
    if f'{model_key}_line' in MODEL_REGISTRY:
        own.append(f'{model_key}_line')
    if model_key.endswith('_line'):
        own.append(model_key[:-len('_line')])
    out = set()
    for name in (*own, *spec['writes'], *spec['makes'], *spec['posts'], *DOOR_KEEPS):
        out |= _labels(name)
    return out


def _note(model) -> None:
    current = _running.get()
    if current is None:
        return
    key, spec = current
    if id(spec) not in _allowed:
        _allowed[id(spec)] = may_write(key[0], spec)
    label = model._meta.concrete_model._meta.label_lower
    if label not in _allowed[id(spec)]:
        _found.append(f'{key[0]}~{key[1]} wrote {label}, which its registration does not declare '
                      f'(register_command writes=, makes= or posts=)')


def _watch(key, spec) -> None:
    base = spec['base']

    @functools.wraps(base)
    def run(ctx):
        outer = _running.get()
        # A command run from inside another (a convert that recalcs) is the outer one's work.
        token = _running.set(outer or (key, spec))
        try:
            return base(ctx)
        finally:
            _running.reset(token)
    spec['base'] = run


@pytest.fixture(scope='session', autouse=True)
def _commands_are_watched():
    from django.db.models import QuerySet
    from django.db.models.signals import pre_delete, pre_save

    def on_row(sender, **_kwargs):
        _note(sender)
    pre_save.connect(on_row, weak=False)
    pre_delete.connect(on_row, weak=False)
    originals = {}
    for name in ('update', 'bulk_create', 'bulk_update', 'delete'):
        originals[name] = original = getattr(QuerySet, name)

        def watched(self, *args, _original=original, **kwargs):
            _note(self.model)
            return _original(self, *args, **kwargs)
        setattr(QuerySet, name, functools.wraps(original)(watched))
    yield
    for name, original in originals.items():
        setattr(QuerySet, name, original)
    pre_save.disconnect(on_row)
    pre_delete.disconnect(on_row)


@pytest.fixture(autouse=True)
def _commands_write_what_they_declare():
    from apps.core.services import verbs
    for key, spec in list(verbs.COMMANDS.items()):
        if id(spec) not in _wrapped:        # a test may register a stand-in command of its own
            _wrapped.add(id(spec))
            _watch(key, spec)
    _found.clear()
    from apps.core.services import field_projection
    said = field_projection.refusal_not_declared

    def noted(model_key, verb, key):
        _found.append(f'{model_key}~{verb} refused with {key!r}, which its registration does not declare '
                      f'(register_command refused=)')
        said(model_key, verb, key)
    field_projection.refusal_not_declared = noted
    yield
    field_projection.refusal_not_declared = said
    found = sorted(set(_found))
    _found.clear()
    assert not found, '\n'.join(found)
