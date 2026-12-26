"""An agent's cost is raised to the people who own the data (Q656).

Bill, 2026-12-25: "yes Alice can set costs, but should alert the user when she must. Users need
to fix their data." An agent login may view and set cost in operations (access.AGENT_COST_MODELS:
item, inventory layer, work order and its lines, bill of material, serial). Each time one does,
through the save door, an Action is opened for the admins: the record, each cost with its old and
new value, and who set it. It is the mechanism a failing after hook uses (verbs.open_admin_action),
not a second one. While a record's action is open, a further change is added to it.

Only what the agent's own payload named is reported: a figure the server worked out in the same
save is not the agent's. If the action cannot be written the save fails with it: a cost set by an
agent and told to no one is what the ruling forbids.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from apps.core.services import access

REFS_KEY = 'cost_alert'
PRIORITY = 3            # high (1 low … 4 critical)


def _is_agent_login(actor) -> bool:
    """A login whose contact is an agent, whatever role it acts as and whatever flags it carries:
    the alert is about who set the figure, not about what the access check let through. An agent
    login that is also ticked superuser (an older install, S2-017) reads as role superuser to the
    access check and is still an agent here."""
    return (getattr(actor, 'kind', None) in ('user', 'staff')
            and getattr(getattr(actor, 'user', None), 'role', None) == 'agent')


def _cost_leaves(key: str, values: Dict[str, Any], heads) -> Dict[str, Any]:
    """{dotted path: value} for each cost leaf under the top-level fields in ``heads``."""
    out: Dict[str, Any] = {}

    def walk(path: str, value) -> None:
        if isinstance(value, dict) and value:
            for name, inner in value.items():
                walk(f'{path}.{name}', inner)
        elif access.figure_kind(path, key) == 'cost':
            out[path] = value

    for name in heads:
        if name in values:
            walk(name, values[name])
    return out


def _same(a, b) -> bool:
    if a in (None, '', {}, []) and b in (None, '', {}, []):
        return True
    try:
        return abs(float(a) - float(b)) < 1e-9
    except (TypeError, ValueError):
        return a == b


def _heads(payload: dict) -> set:
    """The top-level fields a payload names ('cost.standard' and {'cost': {…}} both name cost)."""
    return {str(k).split('.', 1)[0] for k in payload} if isinstance(payload, dict) else set()


def _values(obj) -> Dict[str, Any]:
    return {f.name: getattr(obj, f.attname, None) for f in obj._meta.concrete_fields}


def _line_model(model_key: str):
    from apps.core.constants.model_registry import get_model
    from apps.core.services.save_line_processing import HEADER_MODELS, LINE_MODEL_MAP, _normalize_model_key
    norm = _normalize_model_key(model_key)
    if norm not in HEADER_MODELS or f'{norm}_line' not in access.AGENT_COST_MODELS:
        return None, None, None
    name, fk = LINE_MODEL_MAP[norm]
    return get_model(name.lower()), f'{fk}_id', f'{norm}_line'


class Watch:
    """What an agent's save may change of cost, read before the save and compared after it."""

    def __init__(self, actor, model_key: str, obj, data: dict, snapshot: Dict[str, Any]):
        self.actor, self.key, self.data = actor, access.model_key(model_key) or model_key, data
        self.heads = _heads(data) - {'lines'}
        self.before = _cost_leaves(self.key, snapshot, self.heads)
        self.line_model, self.line_fk, self.line_key = _line_model(self.key)
        self.lines_before: Dict[int, Dict[str, Any]] = {}
        sent = data.get('lines') if isinstance(data.get('lines'), list) else []
        self.sent_lines = [line for line in sent if isinstance(line, dict)]
        if self.line_model and self.sent_lines and obj.pk:
            self.lines_before = {line.pk: _values(line)
                                 for line in self.line_model.objects.filter(**{self.line_fk: obj.pk})}

    def _line_changes(self, obj) -> list:
        from apps.core.services.save_line_processing import _is_new_line
        if not (self.line_model and self.sent_lines):
            return []
        named = {}                                  # line id -> the fields its payload named
        new_heads: set = set()
        for line in self.sent_lines:
            if _is_new_line(line.get('id')):
                new_heads |= _heads(line)
            else:
                try:
                    named[int(line['id'])] = _heads(line)
                except (TypeError, ValueError):
                    continue
        changes = []
        for line in self.line_model.objects.filter(**{self.line_fk: obj.pk}).order_by('line_number', 'pk'):
            was = self.lines_before.get(line.pk)
            heads = named.get(line.pk, set()) if was is not None else new_heads
            old = _cost_leaves(self.line_key, was or {}, heads)
            new = _cost_leaves(self.line_key, _values(line), heads)
            label = f'line {line.line_number or line.pk}'
            changes += [(f'{label} {path}', old.get(path), value) for path, value in sorted(new.items())
                        if not _same(old.get(path), value)]
        return changes

    def raise_changes(self, obj) -> Optional[int]:
        """Open (or add to) the record's action when the save changed a cost. Returns its id."""
        new = _cost_leaves(self.key, _values(obj), self.heads)
        changes = [(path, self.before.get(path), value) for path, value in sorted(new.items())
                   if not _same(self.before.get(path), value)]
        changes += self._line_changes(obj)
        if not changes:
            return None
        return _open(self.actor, self.key, obj, changes)


def watch(actor, model_key: str, obj, data: dict, snapshot: Dict[str, Any]) -> Optional[Watch]:
    """A Watch when an agent login saves a record on which it may set cost; None for anyone else
    and anywhere else (a Pending is written by the stock services, never typed)."""
    key = access.model_key(model_key) or model_key
    if key not in access.AGENT_COST_MODELS or key == 'pending' or not _is_agent_login(actor):
        return None
    return Watch(actor, model_key, obj, data, snapshot)


def told_of(actor, model_key: str, obj, changes: list) -> Optional[int]:
    """For a command that sets a cost itself (serial~stock): the same action, when the caller is
    an agent login and a cost changed. ``changes`` is [(path, old, new)]."""
    key = access.model_key(model_key) or model_key
    changes = [(path, old, new) for path, old, new in changes if not _same(old, new)]
    if key not in access.AGENT_COST_MODELS or not changes or not _is_agent_login(actor):
        return None
    return _open(actor, key, obj, changes)


def _shown(value) -> str:
    return 'nothing' if value in (None, '', {}, []) else str(value)


def _who(actor) -> str:
    user = actor.user
    name = ' '.join(p for p in (getattr(user, 'name_first', ''), getattr(user, 'name_last', '')) if p)
    said = f'{name or getattr(user, "email", "") or "agent"} (agent login #{user.pk})'
    return said + (f', acting as {actor.acting_as}' if getattr(actor, 'acting_as', None) else '')


def _open(actor, key: str, obj, changes: list) -> int:
    from apps.core.models import Action
    from apps.core.services import verbs
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    label = f'{key} {getattr(obj, "ida", "") or ""} (#{obj.pk})'.replace('  ', ' ')
    said = f'{_who(actor)} set cost on {label}:\n' + '\n'.join(
        f'  {path}: {_shown(old)} → {_shown(new)}' for path, old, new in changes)
    open_one = (Action.objects.filter(**{f'refs__{REFS_KEY}__model': key, f'refs__{REFS_KEY}__record_id': obj.pk})
                .exclude(kanban_column='Complete').order_by('-pk').first())
    if open_one:
        text = (open_one.description or {}).get('en', '') if isinstance(open_one.description, dict) else ''
        save_record(Actor.system(source='cost-alert'), {'description': {'en': f'{text}\n\n{said}'}},
                    model_key='action', record_id=open_one.pk, expected_version=open_one.version)
        return open_one.pk
    return verbs.open_admin_action(
        source='cost-alert',
        title=f'Check the cost an agent set: {label}',
        description=(f'{said}\n\nAn agent may set cost in operations (Q656). Check each figure against '
                     f'your own records and correct the {key} if it is wrong, then complete this action. '
                     f'Further changes by an agent are added here while it is open.'),
        priority=PRIORITY,
        refs={REFS_KEY: {'model': key, 'record_id': obj.pk},
              'links': {key: [{'id': obj.pk}]}})
