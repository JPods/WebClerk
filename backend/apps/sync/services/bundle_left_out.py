"""What a received bundle's Connection may not write: left out, and told (Bill, 2026-12-26, Q680:
"send what is allow. Alert or log what is not send so users can adjust veiw/edit as needed").

A received bundle's rows are the sender's, so they are held to the role and scope of the Connection
they came over. What that role and scope do not allow is left out of the import and everything
else goes in:

  - a row outside the Connection's scope, of a model its role may not make or change, or naming a
    record outside its scope (left out whole: an order without the customer it named is another order)
  - a field the role's edit list does not name, and a cost the role's view list does not show, out
    of a row that is otherwise saved; and the row too when it cannot be saved without that field

**This is the only place anything is left out.** What no file brings at all (a password, a login
flag, a role, a Connection, a record's number, a journal; bundle_import._refuse_...) refuses the whole
bundle, is asked first, and is never softened here.

The door's own functions judge: the edit list by save._enumerated_edit and the line check by
wcapi._not_enumerated, the two the save itself asks. A field the door would still drop, unforeseen here,
refuses the import (bundle_import._save_row), so nothing is left out unsaid.

``split`` is read when a bundle is previewed, approved and imported. Its list is pinned with the
rows (bundle_import.pinned): what was shown as left out is what is left out. After the import ``tell``
writes it on the bundle's process comment and opens one Action for the admins.
"""
from __future__ import annotations

import uuid as _uuid
from typing import Any, Dict, List, Optional, Tuple

from apps.core.services.door import Refused

#: What a new line is nothing without: the leaf that names its item and the one that counts it. A
#: line left without either is not the line that was sent; a description or an ida beside them only
#: says more about it, and is left out alone (Q680; read of fix/w15, M3).
A_NEW_LINE_NEEDS = (('item', 'item_id'), ('quantity', 'active'))
#: Needed when it is sent: 5 cases saved as 5 of our own unit is another order.
A_NEW_LINES_UNIT = 'item.unit_measure'
#: Stands in a row's lines where a line was left out, so lines[n] is still the sender's n. No file
#: can send it (an underscore key is refused by name) and bundle_import._row_for_door drops it.
LEFT_OUT_LINE = {'_left_out': True}
#: The door's refusals that say "your role or scope does not reach this", found only by the trial
#: save (a new customer that would land outside the scope): the row is left out. Any other refusal
#: of the door is a fault in the row and stays one.
NOT_ALLOWED = ('outside_scope', 'create_not_permitted', 'edit_filter_denied', 'no_customer_account', 'no_rep_account')
#: The door's refusals that name a field the record is missing.
INCOMPLETE = ('validation_failed', 'incomplete_document')
#: The most lines a comment and an Action list; the whole list is on the bundle.
MOST_LISTED = 40


def split(bundle, rows: List[Dict[str, Any]]) -> Tuple[List[Optional[Dict[str, Any]]], List[Dict[str, Any]]]:
    """(what is written per row, None where the row is left out; what is left out and why).

    An entry of the second list: {row, model, uuid, whole, fields, list, role, why}. ``whole`` is
    true when the row is left out, else ``fields`` names what is; ``list`` is what to widen: create,
    view, edit or scope. Names only, never values. Nothing is written or saved here."""
    if bundle.direction != 'pull':
        return list(rows), []               # made here: the company's own file, held to no Connection
    from apps.core.services.door import Actor
    sender = Actor.for_connection(bundle.connection)
    sees: Dict[str, Any] = {}
    writes: List[Optional[Dict[str, Any]]] = []
    left: List[Dict[str, Any]] = []
    for i, row in enumerate(rows):
        whole = _row_outside(sender, row, sees) or points_at_left_out(row, rows, writes)
        kept = None
        if whole is None:
            kept, lost = _fields_outside(sender, row)
            left += [entry(i, row, sender.role, fields=names, which=which, why=why) for which, why, names in lost]
            whole = _nothing_without(row, kept, [n for _, _, names in lost for n in names])
        if whole is not None:
            left.append(entry(i, row, sender.role, whole=True, which=whole[0], why=whole[1]))
        writes.append(kept if whole is None else None)
    return writes, left


def entry(i: int, row: Dict[str, Any], role: str, *, which: str, why: str, whole: bool = False, fields=()) -> Dict[str, Any]:
    from apps.core.services.door import resolve_model
    return {'row': i, 'model': resolve_model(row['model_name'])[2], 'uuid': str(row['uuid']), 'whole': whole,
            'fields': sorted(fields), 'list': which, 'role': role, 'why': why}


# ── a row the Connection does not reach ─────────────────────────────────

def _row_outside(sender, row, sees) -> Optional[Tuple[str, str]]:
    """(what to widen, why) when this row is outside the Connection's role or scope, else None."""
    from apps.core.services.door import resolve_model
    from apps.core.services.record_serialize import visible_queryset
    from apps.core.services.role_filter import can_create, get_user_filter_config
    from apps.core.services.verbs import changeable
    from apps.sync.services.bundle_import import POINTERS, TEXT_POINTERS, _at_row, _line_target, _pointer_target

    def seen(model_key):
        if model_key not in sees:
            sees[model_key] = visible_queryset(model_key, actor=sender)[1]
        return sees[model_key]

    model_cls, _, key = resolve_model(row['model_name'])
    pk = model_cls.objects.filter(uuid=row['uuid']).values_list('pk', flat=True).first()
    if pk is None and not can_create(sender, key):
        return 'create', f'role {sender.role} may not create a {key}'
    if pk is not None and not seen(key).filter(pk=pk).exists():
        return 'scope', f'the record is outside what role {sender.role} may view with this Connection\'s scope'
    if not (get_user_filter_config(sender, key) or {}).get('edit'):
        return 'edit', f'role {sender.role} may edit nothing on a {key}'
    if pk is not None and not changeable(sender, key).filter(pk=pk).exists():
        return 'scope', f'the record is one role {sender.role} may view and not edit with this Connection\'s scope'
    for holder, target_of in [(row, lambda n: _pointer_target(model_cls, n))] + [(line, _line_target) for line in _lines(row)]:
        for pointer, target in (holder.get(POINTERS) or {}).items():
            target_cls = target_of(pointer)
            if target_cls is None or not any(f.name == 'uuid' for f in target_cls._meta.concrete_fields):
                continue                    # nothing it could point at: the door says so
            there = target_cls.objects.filter(uuid=_uuid.UUID(str(target))).values_list('pk', flat=True).first()
            if there is None:
                continue                    # an earlier row of this bundle, judged as a row
            try:
                target_key = resolve_model(target_cls._meta.model_name)[2]
                reached = seen(target_key).filter(pk=there).exists()
            except Refused:
                target_key, reached = target_cls._meta.model_name, False
            if not reached:
                return 'scope', f'{POINTERS}.{pointer} names a {target_key} outside this Connection\'s scope'
    for path, target_key, field in TEXT_POINTERS.get(key, ()):
        text = _at_row(row, path)
        if not isinstance(text, str) or not text.strip():
            continue
        named = resolve_model(target_key)[0].objects.filter(**{f'{field}__iexact': text.strip()})
        if named.exclude(pk__in=seen(target_key).values('pk')).exists():
            return 'scope', f'{path} names a {target_key} outside this Connection\'s scope'
    return None


def points_at_left_out(row, rows, writes) -> Optional[Tuple[str, str]]:
    """A row that points to an earlier row of the bundle which is left out and is not here: it
    would point at nothing."""
    from apps.core.services.door import resolve_model
    from apps.sync.services.bundle_import import POINTERS
    gone = {str(_uuid.UUID(str(rows[n]['uuid']))): n for n, kept in enumerate(writes) if kept is None and
            not resolve_model(rows[n]['model_name'])[0].objects.filter(uuid=rows[n]['uuid']).exists()}
    if not gone:
        return None
    for holder in [row, *_lines(row)]:
        for pointer, target in (holder.get(POINTERS) or {}).items():
            n = gone.get(str(_uuid.UUID(str(target))))
            if n is not None:
                return 'scope', f'{POINTERS}.{pointer} names row {n}, which is left out'
    return None


def _lines(row) -> List[Dict[str, Any]]:
    return [l for l in row['lines'] if isinstance(l, dict)] if isinstance(row.get('lines'), list) else []


# ── a field the role's lists do not name ────────────────────────────────

def _fields_outside(sender, row) -> Tuple[Dict[str, Any], List[Tuple[str, str, List[str]]]]:
    """(the row as the role may write it, [(list, why, the fields left out)])."""
    from apps.core.constants.model_registry import MODEL_REGISTRY
    from apps.core.services.door import resolve_model
    from apps.core.services.save import (DEFAULT_LANGUAGE, SYSTEM_ONLY_FIELDS, TRANSACTION_LINE_MODELS, _enumerated_edit,
                                         _wrap_i18n)
    from apps.sync.services.bundle_import import POINTERS, ROUTE_KEYS, _at, _same, pointer_place
    from apps.transactions.views.wcapi import _not_enumerated
    model_cls, _, key = resolve_model(row['model_name'])
    here = model_cls.objects.filter(uuid=row['uuid']).first()
    has_lines = isinstance(row.get('lines'), list) and f'{key}_line' in MODEL_REGISTRY

    def allowed(payload):
        kept = _enumerated_edit(sender, here or model_cls(), key, payload)[0]
        if has_lines and key in TRANSACTION_LINE_MODELS:        # a document with its lines is asked this too
            kept = _without(kept, _not_enumerated(sender, key, kept))
        return kept

    sent = _wrap_i18n(model_cls, {k: v for k, v in row.items() if k not in ROUTE_KEYS and k != POINTERS}, DEFAULT_LANGUAGE)
    try:
        kept = allowed(sent)
    except Refused:
        return row, []                      # a fault in the row, which the trial save names
    # What the record already holds is no request to change it, and is not mentioned.
    edit = [name for name in _lost(sent, kept) if here is None or not _same(_at(here, name), _at_path(sent, name))]
    points: Dict[str, Any] = {}
    for name, target in (row.get(POINTERS) or {}).items():
        place = pointer_place(model_cls, name)
        asked = ({place[1]: 0} if place and place[0] == 'column' else
                 {'refs': {'links': {place[1]: [{'id': 0}]}}} if place else None)
        if asked is None or allowed(asked) == asked:
            points[name] = target           # a pointer this model does not have is the door's to name
        else:
            edit.append(f'{POINTERS}.{name}')
    out = {**{k: v for k, v in row.items() if k in ROUTE_KEYS}, **kept, **({POINTERS: points} if points else {})}
    view: List[str] = []
    if has_lines:
        out['lines'], line_edit, view = _lines_allowed(sender, key, row['lines'])
        edit += line_edit
    system = [n for n in edit if n in SYSTEM_ONLY_FIELDS]
    edit = [n for n in edit if n not in system]
    return out, [found for found in (
        ('edit', f'set by WebClerk or an admin, not by role {sender.role}', system),
        ('edit', f'not in what role {sender.role} may edit on a {key}', edit),
        ('view', f'role {sender.role} does not view cost, so the server sets it', view)) if found[2]]


def _lines_allowed(sender, key, lines) -> Tuple[List[Any], List[str], List[str]]:
    """(the lines as the role may write them; left out by the edit
    list; by the view list). A line left out keeps its place (LEFT_OUT_LINE)."""
    from apps.core.services.save_line_processing import drop_unseen_cost
    from apps.sync.services.bundle_import import POINTERS
    from apps.transactions.views.wcapi import _not_enumerated
    out: List[Any] = []
    edit: List[str] = []
    view: List[str] = []
    for n, line in enumerate(lines):
        if not isinstance(line, dict):
            out.append(line)                # the door says a line is an object
            continue
        priced = {'lines': [line]}
        if drop_unseen_cost(sender, key, priced):
            view += [f'lines[{n}].{leaf}' for leaf in _lost(line, priced['lines'][0])]
        kept = priced['lines'][0]
        points = dict(kept.get(POINTERS) or {})
        plain = {k: v for k, v in kept.items() if k != POINTERS}
        denied = [d[len('lines.'):] for d in _not_enumerated(sender, key, plain, prefix='lines.')]
        if '_delete' in denied:             # without its mark it would be a change, not a removal
            edit.append(f'lines[{n}]._delete')
            out.append(LEFT_OUT_LINE)
            continue
        kept = _without(plain, denied)
        edit += [f'lines[{n}].{leaf}' for leaf in _lost(plain, kept)]
        if 'item' in points and _not_enumerated(sender, key, {'item': {'item_id': 0}}, prefix='lines.'):
            edit.append(f'lines[{n}].{POINTERS}.item')
            points.pop('item')
        if points:
            kept[POINTERS] = points
        out.append(kept if any(k not in ('uuid', 'version', '_dirty') for k in kept) or kept == line else LEFT_OUT_LINE)
    return out, edit, view


def _nothing_without(row, kept, lost: List[str]) -> Optional[Tuple[str, str]]:
    """(what to widen, why) when what is left of the row is not a record that can be saved."""
    from apps.core.constants.model_registry import MODEL_REGISTRY
    from apps.core.services.door import resolve_model
    from apps.sync.services.bundle_import import POINTERS, ROUTE_KEYS, pointer_place
    if not lost:
        return None
    model_cls, _, key = resolve_model(row['model_name'])
    if not any(k not in ROUTE_KEYS for k in kept) and not any(line != LEFT_OUT_LINE for line in kept.get('lines') or []):
        return 'edit', 'nothing the role may edit is left of it'
    needed: List[str] = []
    if not model_cls.objects.filter(uuid=row['uuid']).exists():
        columns = {name.split('.')[0]: name for name in lost if not name.startswith((POINTERS, 'lines['))}
        for name in lost:
            if name.startswith(f'{POINTERS}.'):
                place = pointer_place(model_cls, name.split('.', 1)[1])
                if place and place[0] == 'column':
                    columns[place[1]] = name
        needed += [columns[f.attname] for f in model_cls._meta.concrete_fields
                   if f.attname in columns and f.attname not in kept and not (f.null or f.blank or f.has_default())]
    if any(name.startswith('lines[') for name in lost):
        line_cls = resolve_model(f'{key}_line')[0] if f'{key}_line' in MODEL_REGISTRY else None
        for n, line in enumerate(row['lines']):
            if not isinstance(line, dict) or line.get('_delete'):
                continue
            if line_cls is not None and line.get('uuid') and line_cls.objects.filter(uuid=line['uuid']).exists():
                continue                    # a line already here keeps what it has
            needed += _line_needed(n, kept['lines'][n], lost)
    if needed:
        return 'edit', f'it cannot be saved without {", ".join(sorted(set(needed)))}, which the role may not edit'
    return None


def _line_needed(n: int, kept: Dict[str, Any], lost: List[str]) -> List[str]:
    """What was left out of new line n and it is not the same line without. ``kept`` is what is left of it."""
    from apps.sync.services.bundle_import import POINTERS
    needed = [name for name in lost if name == f'lines[{n}].{A_NEW_LINES_UNIT}']
    for branch, leaf in A_NEW_LINE_NEEDS:
        if _at_path(kept, f'{branch}.{leaf}') is None and _at_path(kept, f'{POINTERS}.{branch}') is None:
            at = (f'lines[{n}].{branch}', f'lines[{n}].{POINTERS}.{branch}')
            needed += [name for name in lost if name in at or name.startswith(f'{at[0]}.')]
    return needed


def by_the_door(refused: Refused, lost: List[str]) -> Optional[Tuple[str, str]]:
    """(what to widen, why) when the trial save of what is left of a row was refused because of the
    role or scope, or for want of a field that was left out; None when the row itself is at fault."""
    import re
    if refused.code in NOT_ALLOWED:
        return 'scope', f'{refused.message.rstrip(".")} ({refused.code})'
    if refused.code in INCOMPLETE:
        said = set(re.findall(r'\w+', f'{refused.message} {refused.details}'))
        roots = {part for name in lost for part in [name.replace('_points_to.', '').split('.')[0]]}
        missing = sorted(r for r in roots if r in said or r.removesuffix('_id') in said)
        if missing:
            return 'edit', f'it cannot be saved without {", ".join(missing)}, which the role may not edit'
    return None


def _at_path(value, path: str):
    for part in path.split('.'):
        value = value.get(part) if isinstance(value, dict) else None
    return value


def _lost(sent, kept, at: str = '') -> List[str]:
    """The dotted names of what is in ``sent`` and not in ``kept``; a list by its elements' leaves."""
    if sent == kept:
        return []
    if isinstance(sent, dict) and sent and isinstance(kept, (dict, type(None))):
        return [name for k, v in sent.items() if k not in (kept or {}) or (kept or {})[k] != v
                for name in _lost(v, (kept or {}).get(k), f'{at}.{k}' if at else str(k))]
    if (isinstance(sent, list) and sent and all(isinstance(v, dict) for v in sent)
            and (kept is None or (isinstance(kept, list) and len(kept) == len(sent)))):
        return sorted({name for n, v in enumerate(sent) for name in _lost(v, kept[n] if kept else None, at)})
    return [at]


def _without(value, paths: List[str]):
    """``value`` without the leaves at these paths; a branch left empty by it goes too. A path
    reaches into every element of a list, as the enumeration names it."""
    if not paths:
        return value
    if isinstance(value, list):
        return [_without(v, paths) for v in value]
    if not isinstance(value, dict):
        return value
    out = {}
    for k, v in value.items():
        if k in paths:
            continue
        under = [p[len(k) + 1:] for p in paths if p.startswith(f'{k}.')]
        inner = _without(v, under)
        if under and inner in ({}, []) or (isinstance(inner, list) and under and not any(inner)):
            continue
        out[k] = inner
    return out


# ── telling the users ───────────────────────────────────────────────────

def lines_of(left: List[Dict[str, Any]]) -> List[str]:
    """One sentence per entry, by row."""
    said = []
    for e in sorted(left, key=lambda e: (e['row'], not e['whole'])):
        name = f"Row {e['row']} ({e['model']} {e['uuid']})"
        said.append(f"{name}: the row is left out: {e['why']}." if e['whole']
                    else f"{name}: {', '.join(e['fields'])} left out: {e['why']}.")
    return said


def counts(left: List[Dict[str, Any]]) -> Dict[str, int]:
    gone = {e['row'] for e in left if e['whole']}
    return {'left_out_rows': len(gone),
            'left_out_fields': sum(len(e['fields']) for e in left if e['row'] not in gone)}


def tell(bundle, left: List[Dict[str, Any]], user) -> Optional[int]:
    """After the import: what was left out, on the bundle's process comment and as one Action for
    the admins (verbs.open_admin_action, as a failing hook and an agent's costs are raised).
    Returns the Action's id; None, and nothing written, when nothing was left out."""
    if not left:
        return None
    from apps.core.services.comment_stamp import append_comment
    from apps.core.services.verbs import open_admin_action
    conn, n = bundle.connection, counts(left)
    said = lines_of(left)
    listed = '\n'.join(said[:MOST_LISTED])
    if len(said) > MOST_LISTED:
        listed += f'\n(and {len(said) - MOST_LISTED} more: the whole list is on the bundle, config.import_run.left_out)'
    models = sorted({e['model'] for e in left})
    head = (f"Bundle {bundle.pk} from Connection {conn.pk} ({conn.name}, role {conn.role}) was imported without "
            f"{n['left_out_rows']} row(s) and {n['left_out_fields']} field(s) that its role or scope does not allow.")
    action_id = open_admin_action(
        source='bundle-import',
        title=f'Check what bundle {bundle.pk} from {conn.name} was not allowed to bring',
        description=(f'{head}\n\n{listed}\n\nIf the sender should bring these, widen what the Connection may write '
                     f'and ask for the bundle again: the scope is on Connection {conn.pk}; what role {conn.role} may '
                     f'create, view and edit is in the model\'s Setting (wc:model for {", ".join(models)}, '
                     f'config.access.roles.{conn.role}) and holds for everyone with that role, so another role on '
                     f'the Connection may be the better change. If the sender should not, complete this action.'),
        priority=2,
        refs={'bundle_left_out': {'bundle_id': bundle.pk, 'connection_id': conn.pk, 'role': conn.role}})
    append_comment(bundle, 'process', f'{head} Action {action_id} asks the admins.\n{listed}', user=user,
                   source='bundle~import', data={'action_id': action_id, **n})
    type(bundle).objects.filter(pk=bundle.pk).update(comments=bundle.comments)
    return action_id
