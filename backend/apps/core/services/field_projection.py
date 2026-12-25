"""
Field Projection Service — positive lists of leaves.

- filter_data_by_fields(): view projection — only named leaves leave the server
- validate_edit_fields(): edit check — every changed leaf must be named

A list is a set of leaf paths (apps/core/services/field_leaves). There is no
wildcard and no parent path: naming "totals" grants nothing; "totals.total"
grants that value. An element of a list of objects shares the list's path
(lines.quantity.ordered is that value on every line). A leaf whose value is a
list of plain values or an outside payload is passed whole.

Rules live in each model's wc:model Setting (apps/core/services/access.py).
"""
from __future__ import annotations

import copy
from typing import TYPE_CHECKING, Iterable, Optional

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractUser

from apps.core.services.role_filter import get_allowed_fields


# =============================================================================
# Paths
# =============================================================================

def is_field_allowed(field_path: str, allowed_fields: Iterable[str]) -> bool:
    """True only when field_path is itself a named leaf."""
    return field_path in set(allowed_fields or ())


def _reachable(path: str, allowed: set) -> bool:
    """True when path is a named leaf or lies on the way to one."""
    if path in allowed:
        return True
    prefix = path + '.'
    return any(a.startswith(prefix) for a in allowed)


def _leaf_paths(value, prefix: str) -> set:
    """Every leaf path a value occupies under prefix."""
    if isinstance(value, dict):
        if not value:
            return {prefix} if prefix else set()
        out = set()
        for k, v in value.items():
            out |= _leaf_paths(v, f'{prefix}.{k}' if prefix else k)
        return out
    if isinstance(value, list) and value and all(isinstance(v, dict) for v in value):
        out = set()
        for v in value:
            out |= _leaf_paths(v, prefix)
        return out
    return {prefix}


# =============================================================================
# View projection
# =============================================================================

def _project(value, prefix: str, allowed: set):
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            path = f'{prefix}.{k}' if prefix else k
            if path in allowed:
                out[k] = copy.deepcopy(v)
            elif _reachable(path, allowed) and isinstance(v, (dict, list)):
                out[k] = _project(v, path, allowed)
        return out
    if isinstance(value, list):
        return [_project(v, prefix, allowed) for v in value if isinstance(v, dict)]
    return None


def filter_data_by_fields(data: dict, allowed_fields: Iterable[str], mode: str = "view") -> dict:
    """Keep only the named leaves of a record. Nothing named → nothing returned."""
    if not data or not allowed_fields:
        return {}
    return _project(data, '', set(allowed_fields))


def filter_response_data(actor, model_name: str, data: dict) -> dict:
    """Project a record to what this actor's role may see."""
    from apps.core.services import access
    from apps.core.services.door import as_actor
    actor = as_actor(actor)
    if access.is_open_read(model_name):
        return data if actor.role else {}
    from apps.core.services.record_serialize import strip_never_served
    allowed = get_allowed_fields(actor, model_name, mode="view")
    out = strip_never_served(model_name, filter_data_by_fields(data, allowed))
    # A computed value (Contact.phone, OrgBase.address_full, …) is not a column a Setting
    # names; it is served to a role that may view the field it is derived from.
    derived = _computed_from(model_name)
    if derived and out is not None:
        allowed = set(allowed)
        for name, source in derived.items():
            if source in allowed and name in data:
                out[name] = data[name]
    return out


def written_record(actor, model_name: str, obj) -> dict:
    """The record as the answer to a write carries it (a save, a command): its stored columns,
    through the same projection as a read.

    The answer was built apart from the read and knew no role, so anyone who could get a save
    through received every column of the record (L9-001). Our own code, which is not a caller,
    gets the columns whole, less what no answer ever carries.
    """
    from django.forms.models import model_to_dict
    from apps.core.services.door import as_actor
    from apps.core.services.record_serialize import NEVER_SERVED, strip_never_served
    actor = as_actor(actor)
    data = strip_never_served(model_name, model_to_dict(
        obj, fields=[f.name for f in obj._meta.concrete_fields if f.name not in NEVER_SERVED]))
    if not actor.is_guarded:
        return data
    return filter_response_data(actor, model_name, data)


def command_answer(actor, model_name: str, result):
    """What a command hands back, as the answer to its caller carries it.

    A command builds its own result, and where a key of it names a column of the command's
    model the value is that record's: it leaves as a read would let it, so a secret
    (connection.encryption is a leaf of no role) or a leaf the role's view list holds back is
    not handed out by a command that happens to return it. A structured value is projected
    leaf by leaf; a plain value under a structured column (a line's quantity as one number) is
    the command's summary of it and goes to a role that views a leaf of that column. A key
    that names no column is the command's own word (a count, a message) and passes. Our own
    code is not a caller.
    """
    from apps.core.services.door import as_actor, resolve_model
    from apps.core.services.record_serialize import NEVER_SERVED
    actor = as_actor(actor)
    if not isinstance(result, dict) or not actor.is_guarded:
        return result
    model_cls, model_key, _norm = resolve_model(model_name)
    columns = {n for f in model_cls._meta.concrete_fields for n in (f.name, f.attname)}
    held = {k: v for k, v in result.items() if k in columns and k not in NEVER_SERVED}
    if not held:
        return {k: v for k, v in result.items() if k not in columns}
    shown = filter_response_data(actor, model_key, dict(held))
    viewed = set(get_allowed_fields(actor, model_key, mode="view") or ())
    for name, value in held.items():
        if name not in shown and not isinstance(value, (dict, list)) and _reachable(name, viewed):
            shown[name] = value
    return {k: shown.get(k, v) for k, v in result.items()
            if k not in columns or k in shown}


# =============================================================================
# Read criteria: what a caller may filter, search and order on
# =============================================================================

#: Comparisons a role's scope ends a key with (customer_id__in, refs__links__customer__contains).
_SCOPE_LOOKUPS = frozenset({'in', 'contains', 'exact', 'iexact', 'icontains', 'isnull',
                            'gt', 'gte', 'lt', 'lte', 'has_key'})


def _scope_paths(scope) -> set:
    """The dotted paths a role's row scope names: {'customer_id', 'refs.links.customer'}."""
    out: set = set()
    if isinstance(scope, list):
        for part in scope:
            out |= _scope_paths(part)
    elif isinstance(scope, dict):
        for key, value in scope.items():
            if key in ('OR', 'AND', '$or'):
                out |= _scope_paths(value)
                continue
            parts = str(key).split('__')
            if len(parts) > 1 and parts[-1] in _SCOPE_LOOKUPS:
                parts = parts[:-1]
            out.add('.'.join(parts))
    return out


def criteria_paths(actor, model_name: str) -> Optional[frozenset]:
    """The paths this actor may name in a filter, a search field or an ordering.

    A row that comes back, or its place in the list, says something about the value it was
    chosen by, so a caller chooses rows only by what the caller may read (S2-003): the leaves of
    the role's view list, and the fields the role's own row scope is written on (the door already
    chooses the caller's rows by those). None: nothing is held back, which is our own code and a
    role on an open-read model, as in filter_response_data.
    """
    from apps.core.services import access
    from apps.core.services.door import as_actor
    from apps.core.services.role_filter import get_user_filter_config
    actor = as_actor(actor)
    if not actor.is_guarded:
        return None
    if actor.kind == 'public':
        return frozenset(access.public_fields(model_name))
    if access.is_open_read(model_name):
        return None if actor.role else frozenset()
    block = get_user_filter_config(actor, model_name) or {}
    paths = set(get_allowed_fields(actor, model_name, mode="view")) | _scope_paths(block.get('scope'))
    if access.model_key(model_name) == 'contact' and actor.user_id:
        paths.add('id')            # a person always reaches their own contact, by its id (visible_queryset)
    return frozenset(paths)


def in_criteria(path: str, allowed: Optional[frozenset]) -> bool:
    """May a dotted path be named: it is a listed path, or lies under one that is served whole
    (refs.links is listed as one path, with no leaves beneath)."""
    if allowed is None:
        return True
    parts = path.split('.')
    return any('.'.join(parts[:i]) in allowed for i in range(1, len(parts) + 1))


def _computed_from(model_name: str) -> dict:
    from apps.core.services import access
    from apps.core.utils import registry
    try:
        model_cls = registry.resolve(access.model_key(model_name))
    except Exception:  # noqa: BLE001 — an unknown model has nothing derived
        return {}
    return getattr(model_cls, 'COMPUTED_FROM', None) or {}


def filter_lines_data(lines: list, allowed_line_fields: Iterable[str]) -> list:
    """Project line records to the named leaves."""
    allowed = set(allowed_line_fields or ())
    return [_project(line, '', allowed) for line in (lines or []) if isinstance(line, dict)]


def filter_setting_layout(actor, setting_data: dict) -> dict:
    """Drop layout columns for fields this actor's role may not see.

    Applies to wc:model / wc:workbench_fields Settings describing parent_model.
    A role that may see nothing on the model gets no columns.
    """
    if setting_data.get('purpose', '') not in ('wc:model', 'wc:workbench_fields'):
        return setting_data
    target_model = setting_data.get('parent_model', '')
    config = setting_data.get('config')
    if not target_model or not isinstance(config, dict) or not isinstance(config.get('layout'), dict):
        return setting_data

    allowed = set(get_allowed_fields(actor, target_model, mode="view"))
    # A computed column (OrgBase.display_name, Contact.phone, …) is no leaf a Setting names;
    # the record carries it when the role may view its source (filter_response_data), so the
    # column stays for the same reason. Found 2026-11-03: every customer, vendor, manufacturer,
    # employee, other_org, rep and contact list lost display_name/phone/address_full/domain.
    for name, source in _computed_from(target_model).items():
        if source in allowed:
            allowed.add(name)

    def column_allowed(col) -> bool:
        field = col if isinstance(col, str) else (col.get('field', '') if isinstance(col, dict) else '')
        # A column under a path the role sees whole (refs.links is listed as one path, with no
        # leaves beneath) is seen too: refs.links.action, the next action (2026-11-28).
        parts = field.split('.')
        under = any('.'.join(parts[:i]) in allowed for i in range(1, len(parts)))
        return bool(field) and (under or _reachable(field, allowed))

    def filter_tree(node):
        if isinstance(node, list):
            return [item for item in node
                    if not isinstance(item, (str, dict)) or
                    (isinstance(item, dict) and 'field' not in item) or column_allowed(item)]
        if isinstance(node, dict):
            # layout.tabs names panels (contacts, touches, files), not fields: it is never
            # filtered as columns. Found 2026-11-13: the action card lost its contacts tab.
            return {k: (v if k == 'tabs'
                        else [c for c in v if column_allowed(c)] if k == 'columns' and isinstance(v, list)
                        else filter_tree(v))
                    for k, v in node.items()}
        return node

    result = dict(setting_data)
    result['config'] = dict(config)
    result['config']['layout'] = filter_tree(config['layout'])
    return result


# =============================================================================
# Edit validation
# =============================================================================

def get_modified_fields(original: dict, modified: dict) -> set:
    """Leaf paths whose value differs between original and modified."""
    changes: set = set()
    _compare(original or {}, modified or {}, '', changes)
    return changes


def _compare(orig, mod, prefix: str, changes: set) -> None:
    if orig == mod:
        return
    if isinstance(orig, dict) and isinstance(mod, dict):
        for key in set(orig) | set(mod):
            _compare(orig.get(key), mod.get(key), f'{prefix}.{key}' if prefix else key, changes)
        return
    # A replaced value: every leaf it had or now has has changed.
    before = _leaf_paths(orig, prefix) if orig not in (None, {}, []) else set()
    after = _leaf_paths(mod, prefix) if mod not in (None, {}, []) else set()
    changes |= (before | after) or {prefix}


def validate_edit_fields(original: Optional[dict], modified: dict,
                         allowed_fields: Iterable[str]) -> tuple[bool, list]:
    """(ok, disallowed leaf paths). Every changed leaf must be named in allowed_fields."""
    allowed = set(allowed_fields or ())
    changed = _leaf_paths(modified or {}, '') if original is None else get_modified_fields(original, modified)
    disallowed = sorted(p for p in changed if p not in allowed)
    return not disallowed, disallowed


def validate_user_edit(actor, model_name: str,
                       original: Optional[dict], modified: dict) -> tuple[bool, list]:
    """Validate an edit against the actor's role edit list."""
    from apps.core.services import access
    from apps.core.services.door import as_actor
    actor = as_actor(actor)
    if access.is_open_read(model_name):
        return (True, []) if actor.may_write_open_read else (False, [f'{model_name}: superuser only'])
    return validate_edit_fields(original, modified, get_allowed_fields(actor, model_name, mode="edit"))
