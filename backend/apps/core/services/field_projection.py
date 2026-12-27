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

import logging

from apps.core.services.role_filter import get_allowed_fields

logger = logging.getLogger(__name__)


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
        if access.reads_openly(actor, model_name):
            return data
        return _setting_from_outside(data) if actor.role else {}
    from apps.core.services.record_serialize import strip_never_served
    allowed = get_allowed_fields(actor, model_name, mode="view")
    out = strip_never_served(model_name, filter_data_by_fields(data, allowed))
    if actor.role == 'rep' and out:
        _own_commission(actor, out)
    # A computed value (Contact.phone, OrgBase.address_full, …) is not a column a Setting
    # names; it is served to a role that may view the field it is derived from.
    derived = _computed_from(model_name)
    if derived and out is not None:
        allowed = set(allowed)
        for name, source in derived.items():
            if source in allowed and name in data:
                out[name] = data[name]
    return out


def _own_commission(actor, record: dict) -> None:
    """A rep reads their own commission and nobody else's (Q571, Bill 2026-12-25), on a document and
    on each of its lines, wherever a record is served. Where every entry is theirs the commission is
    served as it stands; otherwise their own entries alone, for its total and basis are not theirs."""
    mine = {str(pk) for pk in actor.context()['org_ids'].get('rep') or []}
    lines = record.get('lines')
    for part in [record, *(lines if isinstance(lines, list) else [])]:
        held = part.get('commission') if isinstance(part, dict) else None
        if not isinstance(held, dict):
            continue
        reps = held.get('reps') if isinstance(held.get('reps'), list) else []
        own = [entry for entry in reps if isinstance(entry, dict) and str(entry.get('rep_id')) in mine]
        if not own or len(own) != len(reps):
            part['commission'] = {'reps': own}


#: What a rep is told when part of a commission they sent is another rep's, or is shared with one.
SHARED_COMMISSION = ('Not saved: a commission another rep shares, beyond your own part of it. Your part is saved; '
                     'ask your sales manager for the rest.')


def with_hidden_commission(actor, stored, now) -> tuple:
    """``(commission, whole)``: what a rep's save of a quote's or order's commission stores (Q743: a rep may
    change their commission). They are served their own entries alone (_own_commission), so what they send back
    lacks any other rep's: those stand as stored, with the basis they were figured on, and ``whole`` is False
    when the save asked to change one. An entry that names no rep is their own. A commission nobody else is on
    is theirs to set, as it is for sales; any other role's save passes through."""
    if actor is None or actor.role != 'rep' or now == stored:
        return now, True
    mine = list(actor.context()['org_ids'].get('rep') or [])
    names = {str(pk) for pk in mine}
    sent = now if isinstance(now, dict) else {}
    entries = [e for e in (sent.get('reps') if isinstance(sent.get('reps'), list) else []) if isinstance(e, dict)]
    if mine and any(not e.get('rep_id') for e in entries):
        from apps.orgs.models import OrgBase
        me = OrgBase.objects.filter(pk=mine[0]).values('ida', 'company').first() or {}
        own = {'rep_id': mine[0], 'rep_ida': me.get('ida') or '', 'name': me.get('company') or ''}
        entries = [e if e.get('rep_id') else {**e, **own} for e in entries]
    held = stored if isinstance(stored, dict) else {}
    on_it = [e for e in (held.get('reps') if isinstance(held.get('reps'), list) else []) if isinstance(e, dict)]
    hidden = {str(e.get('rep_id')) for e in on_it} - names
    if not hidden:
        return ({**now, 'reps': entries} if entries else now), True
    taken = [e for e in entries if str(e.get('rep_id')) not in hidden]
    reps = []
    for entry in on_it:                                     # each in its place; the rep's own as sent, or gone
        if str(entry.get('rep_id')) in hidden:
            reps.append(entry)
        else:
            reps += [e for e in taken if str(e.get('rep_id')) == str(entry.get('rep_id'))]
            taken = [e for e in taken if str(e.get('rep_id')) != str(entry.get('rep_id'))]
    kept = [e for e in on_it if str(e.get('rep_id')) in hidden]
    whole = (all(e in kept for e in entries if str(e.get('rep_id')) in hidden)
             and all(held.get(k) == v for k, v in sent.items() if k not in ('reps', 'total')))
    return {**held, 'reps': reps + taken}, whole


def _setting_from_outside(data: dict) -> dict:
    """A Setting as a rep reads it (access.REP_SETTINGS says which): the company profile as far as a
    document prints it, and any other without the roles' access. A row that does not say its purpose is
    cut like the profile."""
    from apps.core.services import access
    if data.get('purpose') in (None, '', 'wc:company_profile'):
        return filter_data_by_fields(data, access.SETTING_NAMES + access.PROFILE_SHOWN)
    config = data.get('config')
    if isinstance(config, dict) and 'access' in config:
        return {**data, 'config': {key: value for key, value in config.items() if key != 'access'}}
    return data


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


def command_answer(actor, model_name: str, verb: str, result):
    """What a command hands back, as the answer to its caller carries it.

    A command builds its own result, and the door cannot tell from a key whose value it holds.
    So the command's registration says (verbs.Holds), and this is the one place it is applied:

    - a key that names a column of the part's model is that record's value: it leaves as a read
      would let it, so a secret (connection.encryption is a leaf of no role) or a leaf the role's
      view list holds back is not handed out by a command that happens to return it. A structured
      value is projected leaf by leaf; a plain value under a structured column (a line's quantity
      as one number) is the command's summary of it and goes to a role that views a leaf of it;
    - a key the registration ``shows`` leaves to a caller whose view list names its leaf;
    - a key it ``holds`` is rows of another model: each row is one the caller could read, or it
      is left out, and its values pass that model's view list in the same way;
    - a key it ``says`` is the command's own word (a count, a message) and passes.

    Our own code is not a caller.
    """
    from apps.core.services.door import as_actor
    from apps.core.services.verbs import COMMANDS
    actor = as_actor(actor)
    if not isinstance(result, dict) or not actor.is_guarded:
        return result
    return _answer_part(actor, COMMANDS[(model_name, verb)]['answer'], result)


def _columns(model_key: str) -> set:
    from apps.core.services.door import resolve_model
    return {n for f in resolve_model(model_key)[0]._meta.concrete_fields for n in (f.name, f.attname)}


def _viewed(actor, model_key: str) -> frozenset:
    return frozenset(get_allowed_fields(actor, model_key, mode="view") or ())


def _views(leaf: str, model_key: str, viewed: frozenset) -> bool:
    """A role views a leaf its list names, and a branch when it views every leaf under it (a
    figure worked out from a branch tells something of each)."""
    if in_criteria(leaf, viewed):
        return True
    from apps.core.services.field_leaves import model_leaves
    under = [known for known in model_leaves(model_key)['leaves'] if known.startswith(leaf + '.')]
    return bool(under) and all(in_criteria(known, viewed) for known in under)


def shown_leaf(model_key: str, leaf: str) -> tuple:
    """(model, leaf) a ``shows`` entry names: the part's own model, or ``other_model:leaf``."""
    return tuple(leaf.split(':', 1)) if ':' in leaf else (model_key, leaf)


def _keys(part) -> set:
    """The ids a part's rows are scoped by: they leave with any row that does."""
    return {part.by, part.mine, *part.names} - {''}


def _answer_part(actor, part, value: dict) -> dict:
    """One row of a command's answer, of ``part.model``, as this caller is shown it. A key the
    registration does not declare does not leave (run_command refuses such an answer whole)."""
    from apps.core.services.record_serialize import NEVER_SERVED
    model_key = part.model
    columns = _columns(model_key)
    declared = set(part.says) | set(part.tells) | set(part.shows) | set(part.holds)
    held = {k: v for k, v in value.items()
            if k in columns and k not in declared and k not in NEVER_SERVED}
    shown = filter_response_data(actor, model_key, dict(held)) if held else {}
    viewed = _viewed(actor, model_key)
    out = {}
    for key, item in value.items():
        if key in part.says or key in part.tells or key in _keys(part):
            out[key] = item
        elif key in part.shows:
            of, leaf = shown_leaf(model_key, part.shows[key])
            if _views(leaf, of, viewed if of == model_key else _viewed(actor, of)):
                out[key] = item
        elif key in part.holds:
            out[key] = _answer_rows(actor, part.holds[key], item)
        elif key in held:
            if key in shown:
                out[key] = shown[key]
            elif not isinstance(item, (dict, list)) and _reachable(key, viewed):
                out[key] = item
    return out


def _answer_rows(actor, part, value):
    """The rows a part holds of another model: those the caller could read, each projected."""
    if part.of:
        return _rows_by_model(actor, part, value)
    if isinstance(value, dict):
        rows = _answer_rows(actor, part, [value])
        return rows[0] if rows else None
    if not isinstance(value, list):
        return None
    from apps.core.services.record_serialize import visible_queryset
    rows = [row for row in value if isinstance(row, dict)]

    def mine(row) -> bool:
        return bool(part.mine) and actor.user_id is not None and row.get(part.mine) == actor.user_id

    def seen(model_key: str, key: str) -> set:
        ids = {row.get(key) for row in others} - {None}
        return set(visible_queryset(model_key, actor=actor)[1].filter(pk__in=ids)
                   .values_list('pk', flat=True)) if ids else set()
    others = [row for row in rows if not mine(row)]
    if part.by:
        readable = seen(part.model, part.by)
        others = [row for row in others if row.get(part.by) in readable]
    for key, model_key in part.names.items():
        readable = seen(model_key, key)
        others = [row for row in others if row.get(key) is None or row.get(key) in readable]
    kept = {id(row) for row in others}
    return [copy.deepcopy(row) if mine(row) else _answer_part(actor, part, row)
            for row in rows if mine(row) or id(row) in kept]


def _rows_by_model(actor, part, value):
    """Rows of several models, each naming its own (``Holds.of``): every row is judged as a row
    of the model it names, and one that names none we know is left out."""
    import dataclasses
    from apps.core.services.door import Refused, resolve_model
    one = isinstance(value, dict)
    out = []
    for row in ([value] if one else value if isinstance(value, list) else []):
        if not isinstance(row, dict):
            continue
        try:
            model_key = resolve_model(str(row.get(part.of) or ''))[1]
        except Refused:
            continue
        kept = _answer_rows(actor, dataclasses.replace(part, model=model_key, of=''), [row])
        out.extend(kept)
    return (out[0] if out else None) if one else out


_PLAIN = (str, int, float, bool, type(None))


def _is_plain(value) -> bool:
    from decimal import Decimal
    plain = _PLAIN + (Decimal,)
    return isinstance(value, plain) or (isinstance(value, (list, tuple)) and all(isinstance(i, plain) for i in value))


def refusal_not_declared(model_key: str, verb: str, key: str) -> None:
    """A refusal carried rows its command does not declare: they are not sent, and this says so
    in the log. The test suite fails on it (tests/command_writes.py)."""
    logger.error('[DOOR] %s~%s refused with %r, which its registration does not declare (register_command '
                 'refused=); it was left out of the answer', model_key, verb, key)


def refusal_answer(actor, model_key: str, verb: str, value, otherwise):
    """The details of a refusal a command raised, as its caller is shown them.

    A refusal coaches, mostly in plain words, and those pass. Where it lists records (the
    invoices that stop an order closing, the lines still open) it is an answer like any other:
    the command declares the rows (``register_command(refused=...)``) and they pass the same
    projection, so a caller reads in a refusal only what they could read by asking. Rows that
    are not declared are left out and logged. ``otherwise`` stands in for details that are
    neither words nor a declared row.
    """
    from apps.core.services.door import as_actor
    from apps.core.services.verbs import COMMANDS
    actor = as_actor(actor)
    if not actor.is_guarded or _is_plain(value):
        return value
    if not isinstance(value, dict):
        refusal_not_declared(model_key, verb, '(details)')
        return otherwise
    import dataclasses
    from apps.core.services.verbs import EVERY_REFUSAL_SHOWS
    part = COMMANDS[(model_key, verb)]['refused']
    part = dataclasses.replace(part, shows={**EVERY_REFUSAL_SHOWS, **part.shows})
    declared = set(part.says) | set(part.tells) | set(part.shows) | set(part.holds) | _keys(part)
    # A plain word passes unless the command says it shows a leaf; rows pass only as declared.
    rows = {k: v for k, v in value.items() if k in declared and (k in part.shows or not _is_plain(v))}
    for missing in undeclared_in(part, rows):
        refusal_not_declared(model_key, verb, missing)
    out = _answer_part(actor, part, rows)
    for key, item in value.items():
        if key in rows:
            continue
        if _is_plain(item):
            out[key] = item
        else:
            refusal_not_declared(model_key, verb, str(key))
    return out


def undeclared_in(part, value, at: str = '') -> list:
    """What an answer carries that its registration does not declare, as dotted keys: a key that
    is no column, word, shown figure or held part; a word that is not a plain value; a held part
    that is not a row or a list of rows. Empty when the answer is what was declared."""
    from decimal import Decimal
    if not isinstance(value, dict):
        return [f'{at or "(answer)"}: not a row']
    columns = _columns(part.model)
    plain = _PLAIN + (Decimal,)
    out = []
    for key, item in value.items():
        path = f'{at}.{key}' if at else str(key)
        if key in part.says:
            if not (isinstance(item, plain)
                    or (isinstance(item, (list, tuple)) and all(isinstance(i, plain) for i in item))):
                out.append(f'{path}: a word that is not a plain value')
        elif key in part.holds:
            rows = [item] if isinstance(item, dict) else item
            if rows is None:
                continue
            if not isinstance(rows, (list, tuple)):
                out.append(f'{path}: not rows')
                continue
            for row in rows:
                out.extend(undeclared_in(part.holds[key], row, path))
        elif key not in part.shows and key not in part.tells and key not in columns and key not in _keys(part):
            out.append(path)
    return out


# =============================================================================
# Read criteria: what a caller may filter, search and order on
# =============================================================================

def criteria_paths(actor, model_name: str) -> Optional[frozenset]:
    """The paths this actor may name in a filter, a search field or an ordering.

    A row that comes back, or its place in the list, says something about the value it was
    chosen by, so a caller chooses rows only by what the caller may read (S2-003): the leaves of
    the role's view list and nothing else. The fields the role's own row scope is written on are
    not an exception: a link list under refs can name another party, and a filter on it told a
    right guess of that party from a wrong one. None: nothing is held back, which is our own code and a
    role on an open-read model, as in filter_response_data.
    """
    from apps.core.services import access
    from apps.core.services.door import as_actor
    actor = as_actor(actor)
    if not actor.is_guarded:
        return None
    if actor.kind == 'public':
        return frozenset(access.public_fields(model_name))
    if access.is_open_read(model_name):
        if access.reads_openly(actor, model_name):
            return None
        # Every row alike: which rows a path is hidden in is not known while they are being chosen.
        return frozenset(access.SETTING_NAMES + access.PROFILE_SHOWN) if actor.role else frozenset()
    paths = set(get_allowed_fields(actor, model_name, mode="view"))
    if actor.role == 'rep':
        # Served to a rep as their own part of it (_own_commission), so rows are not chosen by the whole.
        paths = {p for p in paths if access.figure_kind(p, access.model_key(model_name) or '') != 'commission'}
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
    A role that may see nothing on the model gets no columns. The dashboard cards (wc:dd_card)
    are held to the same rule: a login is served the cards it can fill (dd_card_metrics.offered).
    """
    if setting_data.get('purpose', '') == 'wc:dd_card' and isinstance(setting_data.get('config'), dict):
        from apps.core.services.dashboard.dd_card_metrics import offered
        return {**setting_data, 'config': offered(actor, setting_data['config'])}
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
